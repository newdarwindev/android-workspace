#include <limits.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include <libavcodec/avcodec.h>
#include <libavutil/error.h>
#include <libavutil/imgutils.h>
#include <libswscale/swscale.h>

#define AW_MAX_DIMENSION 4096
#define AW_MAX_PIXELS 4200000U
#define AW_MAX_PACKET_BYTES (16U * 1024U * 1024U)

struct aw_context {
    AVCodecContext *codec;
    AVFrame *frame;
    struct SwsContext *scale;
};

#if defined(_WIN32)
#define AW_EXPORT __declspec(dllexport)
#else
#define AW_EXPORT __attribute__((visibility("default")))
#endif

AW_EXPORT void *aw_open(void) {
    const AVCodec *decoder = avcodec_find_decoder(AV_CODEC_ID_H264);
    struct aw_context *ctx;

    if (decoder == NULL) {
        return NULL;
    }
    ctx = (struct aw_context *)calloc(1U, sizeof(*ctx));
    if (ctx == NULL) {
        return NULL;
    }
    ctx->codec = avcodec_alloc_context3(decoder);
    ctx->frame = av_frame_alloc();
    if (ctx->codec == NULL || ctx->frame == NULL) {
        avcodec_free_context(&ctx->codec);
        av_frame_free(&ctx->frame);
        free(ctx);
        return NULL;
    }

    av_log_set_level(AV_LOG_ERROR);
    ctx->codec->thread_count = 1;
    ctx->codec->thread_type = 0;
    ctx->codec->max_pixels = AW_MAX_PIXELS;
    ctx->codec->flags |= AV_CODEC_FLAG_LOW_DELAY;
    if (avcodec_open2(ctx->codec, decoder, NULL) < 0) {
        avcodec_free_context(&ctx->codec);
        av_frame_free(&ctx->frame);
        free(ctx);
        return NULL;
    }
    return ctx;
}

AW_EXPORT int aw_decode(void *opaque, const uint8_t *data, int len,
                        uint8_t *rgb, int capacity, int *width, int *height) {
    struct aw_context *ctx = (struct aw_context *)opaque;
    AVPacket *packet;
    int result;
    int frame_width;
    int frame_height;
    size_t pixels;
    size_t output_bytes;
    uint8_t *planes[4] = {NULL, NULL, NULL, NULL};
    int strides[4] = {0, 0, 0, 0};

    if (ctx == NULL || data == NULL || len <= 0 ||
        (unsigned int)len > AW_MAX_PACKET_BYTES || rgb == NULL ||
        capacity < 0 || width == NULL || height == NULL) {
        return -1;
    }

    packet = av_packet_alloc();
    if (packet == NULL) {
        return -2;
    }
    /* av_new_packet allocates AV_INPUT_BUFFER_PADDING_SIZE zeroed tail bytes. */
    result = av_new_packet(packet, len);
    if (result < 0) {
        av_packet_free(&packet);
        return -2;
    }
    memcpy(packet->data, data, (size_t)len);
    result = avcodec_send_packet(ctx->codec, packet);
    av_packet_free(&packet);
    if (result < 0) {
        return result == AVERROR(EAGAIN) ? -3 : -4;
    }

    result = avcodec_receive_frame(ctx->codec, ctx->frame);
    if (result == AVERROR(EAGAIN) || result == AVERROR_EOF) {
        return 0;
    }
    if (result < 0) {
        return -5;
    }

    frame_width = ctx->frame->width;
    frame_height = ctx->frame->height;
    if (frame_width < 1 || frame_height < 1 ||
        frame_width > AW_MAX_DIMENSION || frame_height > AW_MAX_DIMENSION ||
        (size_t)frame_width > (size_t)AW_MAX_PIXELS / (size_t)frame_height) {
        av_frame_unref(ctx->frame);
        return -6;
    }
    pixels = (size_t)frame_width * (size_t)frame_height;
    if (pixels > SIZE_MAX / 3U) {
        av_frame_unref(ctx->frame);
        return -6;
    }
    output_bytes = pixels * 3U;
    if (output_bytes > (size_t)INT_MAX || capacity < (int)output_bytes) {
        av_frame_unref(ctx->frame);
        return -7;
    }

    ctx->scale = sws_getCachedContext(ctx->scale, frame_width, frame_height,
                                      (enum AVPixelFormat)ctx->frame->format,
                                      frame_width, frame_height, AV_PIX_FMT_RGB24,
                                      SWS_BILINEAR, NULL, NULL, NULL);
    if (ctx->scale == NULL ||
        av_image_fill_arrays(planes, strides, rgb, AV_PIX_FMT_RGB24,
                             frame_width, frame_height, 1) < 0) {
        av_frame_unref(ctx->frame);
        return -8;
    }
    result = sws_scale(ctx->scale,
                       (const uint8_t *const *)ctx->frame->data,
                       ctx->frame->linesize, 0, frame_height, planes, strides);
    av_frame_unref(ctx->frame);
    if (result != frame_height) {
        return -8;
    }
    *width = frame_width;
    *height = frame_height;
    return 1;
}

AW_EXPORT void aw_close(void *opaque) {
    struct aw_context *ctx = (struct aw_context *)opaque;
    if (ctx == NULL) {
        return;
    }
    sws_freeContext(ctx->scale);
    av_frame_free(&ctx->frame);
    avcodec_free_context(&ctx->codec);
    free(ctx);
}

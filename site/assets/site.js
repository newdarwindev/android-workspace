(() => {
  const indexUrl = new URL('../releases.json', document.currentScript.src);
  const esc = (value) => String(value).replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const formatSize = (bytes) => {
    if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
    return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  };
  const platformFor = (suffix) => suffix.endsWith('.deb') ? 'Linux XFCE' : suffix.endsWith('.flatpak') ? 'Bazzite' : suffix.startsWith('windows-') ? 'Windows' : 'Linux';
  const labelFor = (suffix) => suffix.endsWith('.deb') ? 'Debian package' : suffix.endsWith('.flatpak') ? 'Flatpak bundle' : suffix.endsWith('.tar.gz') ? 'Portable archive' : suffix.endsWith('-setup.exe') ? 'Installer' : 'Portable ZIP';
  const recommended = (suffix) => suffix.endsWith('.deb') || suffix.endsWith('.flatpak') || suffix.endsWith('-setup.exe');
  const assetHref = (version, name) => `https://github.com/newdarwindev/android-workspace/releases/download/v${encodeURIComponent(version)}/${encodeURIComponent(name)}`;
  const render = async () => {
    try {
      const data = await fetch(indexUrl, {credentials: 'omit'}).then((response) => { if (!response.ok) throw new Error('Missing release index'); return response.json(); });
      const releases = Array.isArray(data.releases) ? data.releases : [];
      if (!releases.length) return;
      const latest = releases[0];
      const meta = document.querySelector('#release-meta');
      if (meta) meta.textContent = `${latest.is_preview ? 'PUBLIC PREVIEW · ' : ''}VERSION ${latest.version}  ·  ${latest.date}  ·  ${latest.files.length} release formats`;
      const list = document.querySelector('#downloads');
      if (list) list.innerHTML = latest.files.map((file) => `<article class="download-row"><span class="download-platform">${platformFor(file.name)}</span><span class="download-format">${labelFor(file.name)}${recommended(file.name) ? ' <span class="recommend-tag">Recommended</span>' : ''}${latest.is_preview && file.name.endsWith('-setup.exe') ? ' <span class="unsigned-tag">Unsigned</span>' : ''}</span><span class="download-integrity"><span>${formatSize(file.size)}</span><code title="SHA-256 ${esc(file.sha256)}">SHA-256 ${esc(file.sha256)}</code></span><a class="download-button" aria-label="Download ${esc(labelFor(file.name))} for ${platformFor(file.name)}" href="${assetHref(latest.version, file.name)}">↓</a></article>`).join('');
      const releaseLink = document.querySelector('#release-page-link');
      if (releaseLink) releaseLink.href = 'latest/';
      const story = document.querySelector('#latest-story');
      if (story && latest.screenshots?.length) {
        const shots = latest.screenshots.slice(0, 3);
        story.innerHTML = `<div class="gallery-teasers">${shots.map((shot) => `<figure class="gallery-teaser"><img src="releases/${encodeURIComponent(latest.version)}/${shot.path.split('/').map(encodeURIComponent).join('/')}" alt="${esc(shot.alt)}"><figcaption><strong>${esc(shot.caption)}</strong><span>${esc(shot.platform)}</span></figcaption></figure>`).join('')}</div><p class="microcopy">${esc(latest.version)} · synthetic test gallery</p>`;
      }
      const archive = document.querySelector('.archive-list');
      if (archive) archive.innerHTML = releases.map((item) => `<li><time datetime="${esc(item.date)}">${esc(item.date)}</time><strong>Android Workspace ${esc(item.version)}${item.is_preview ? ' <span class="preview-tag">Public preview</span>' : ''}</strong><a href="../releases/${encodeURIComponent(item.version)}/">Release notes ↗</a></li>`).join('');
    } catch (_error) {
      // The built-in page copy remains useful if a generated index is unavailable.
    }
  };
  render();
})();

(() => {
  'use strict';

  const FAV_KEY = 'larc_lyrics_favorites_v1';
  const EDITS_KEY = 'larc_lyrics_edits_v1';
  const SHOW_ID_KEY = 'larc_lyrics_show_id_v1';
  const FONT_SCALE_KEY = 'larc_lyrics_font_scale_v1';

  const state = {
    albumsIndex: [],
    albumsById: new Map(),
    allTracks: [],
    favorites: new Set(loadJson(FAV_KEY, [])),
    edits: loadEditsMap(),
    showTranslation: loadJson(SHOW_ID_KEY, true),
    fontScale: clamp(Number(loadJson(FONT_SCALE_KEY, 1)), 0.8, 1.5),
    filter: 'all',
    searchQuery: '',
    currentAlbumId: null,
    currentTrackNumber: null,
    isEditing: false,
    toastTimer: null
  };

  // DOM references
  const el = {
    prismBg: document.getElementById('prismBg'),
    hoverAura: document.getElementById('hoverAura'),
    ambientBg: document.getElementById('ambientBg'),
    ambientBgImage: document.getElementById('ambientBgImage'),

    brandBtn: document.getElementById('brandBtn'),
    offlineStatus: document.getElementById('offlineStatus'),
    favFilterBtn: document.getElementById('favFilterBtn'),
    favCount: document.getElementById('favCount'),
    backupBtn: document.getElementById('backupBtn'),
    editsBadge: document.getElementById('editsBadge'),

    homeView: document.getElementById('homeView'),
    albumView: document.getElementById('albumView'),
    lyricsView: document.getElementById('lyricsView'),

    searchInput: document.getElementById('searchInput'),
    clearSearchBtn: document.getElementById('clearSearchBtn'),
    tabBtns: Array.from(document.querySelectorAll('.tab-btn')),

    searchResultsSection: document.getElementById('searchResultsSection'),
    searchResultsTitle: document.getElementById('searchResultsTitle'),
    searchResultsCount: document.getElementById('searchResultsCount'),
    searchResultsList: document.getElementById('searchResultsList'),

    favoritesSection: document.getElementById('favoritesSection'),
    favoritesMeta: document.getElementById('favoritesMeta'),
    favoritesList: document.getElementById('favoritesList'),

    studioSection: document.getElementById('studioSection'),
    studioGrid: document.getElementById('studioGrid'),
    extrasSection: document.getElementById('extrasSection'),
    extrasGrid: document.getElementById('extrasGrid'),
    singlesSection: document.getElementById('singlesSection'),
    singlesGrid: document.getElementById('singlesGrid'),

    backToHomeBtn: document.getElementById('backToHomeBtn'),
    albumHero: document.getElementById('albumHero'),
    albumTrackMeta: document.getElementById('albumTrackMeta'),
    albumTrackList: document.getElementById('albumTrackList'),

    backToAlbumBtn: document.getElementById('backToAlbumBtn'),
    backToAlbumLabel: document.getElementById('backToAlbumLabel'),
    lyricFavBtn: document.getElementById('lyricFavBtn'),
    lyricFavLabel: document.getElementById('lyricFavLabel'),
    lyricsHeader: document.getElementById('lyricsHeader'),
    toggleTranslationBtn: document.getElementById('toggleTranslationBtn'),
    editLyricsBtn: document.getElementById('editLyricsBtn'),
    spotifyBtn: document.getElementById('spotifyBtn'),
    fontDownBtn: document.getElementById('fontDownBtn'),
    fontUpBtn: document.getElementById('fontUpBtn'),
    fontSizeLabel: document.getElementById('fontSizeLabel'),
    editBar: document.getElementById('editBar'),
    addLineBtn: document.getElementById('addLineBtn'),
    resetEditsBtn: document.getElementById('resetEditsBtn'),
    cancelEditsBtn: document.getElementById('cancelEditsBtn'),
    saveEditsBtn: document.getElementById('saveEditsBtn'),
    lyricsBody: document.getElementById('lyricsBody'),
    prevTrackBtn: document.getElementById('prevTrackBtn'),
    prevTrackTitle: document.getElementById('prevTrackTitle'),
    nextTrackBtn: document.getElementById('nextTrackBtn'),
    nextTrackTitle: document.getElementById('nextTrackTitle'),

    backupModal: document.getElementById('backupModal'),
    closeBackupModalBtn: document.getElementById('closeBackupModalBtn'),
    editedSongsCount: document.getElementById('editedSongsCount'),
    exportEditsBtn: document.getElementById('exportEditsBtn'),
    importEditsBtn: document.getElementById('importEditsBtn'),
    importFileInput: document.getElementById('importFileInput'),

    toast: document.getElementById('toast')
  };

  // Helpers
  function loadJson(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch {
      return fallback;
    }
  }

  function saveJson(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {
      // Ignore storage quota errors
    }
  }

  function loadEditsMap() {
    const raw = loadJson(EDITS_KEY, {});
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
    return raw;
  }

  function saveEditsMap() {
    saveJson(EDITS_KEY, state.edits);
    updateBadges();
  }

  function clamp(num, min, max) {
    if (!Number.isFinite(num)) return 1;
    return Math.min(max, Math.max(min, Math.round(num * 10) / 10));
  }

  function escapeHtml(str) {
    return String(str)
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;')
      .replaceAll("'", '&#39;');
  }

  function showToast(message) {
    el.toast.textContent = message;
    el.toast.hidden = false;
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => {
      el.toast.hidden = true;
    }, 2800);
  }

  // Strict title formatting rule:
  // If title_romaji is non-empty -> "title_original (title_romaji)"
  // Otherwise -> "title_original"
  function formatTitle(track) {
    const orig = track.title_original || '';
    const rom = (track.title_romaji || '').trim();
    return rom ? `${orig} (${rom})` : orig;
  }

  function trackKey(albumId, trackNum) {
    return `${albumId}:${trackNum}`;
  }

  function isFavorite(albumId, trackNum) {
    return state.favorites.has(trackKey(albumId, trackNum));
  }

  function hasCustomEdit(albumId, trackNum) {
    const key = trackKey(albumId, trackNum);
    return Array.isArray(state.edits[key]);
  }

  function getEffectiveLyrics(albumId, track) {
    const key = trackKey(albumId, track.track);
    if (Array.isArray(state.edits[key])) {
      return state.edits[key];
    }
    return Array.isArray(track.lyrics) ? track.lyrics : [];
  }

  function getAlbumMeta(albumId) {
    return state.albumsIndex.find((a) => a.id === albumId) || {};
  }

  function toggleFavorite(albumId, trackNum) {
    const key = trackKey(albumId, trackNum);
    if (state.favorites.has(key)) {
      state.favorites.delete(key);
    } else {
      state.favorites.add(key);
    }
    saveJson(FAV_KEY, Array.from(state.favorites));
    updateBadges();
  }

  function updateBadges() {
    const favCount = state.favorites.size;
    el.favCount.textContent = String(favCount);
    el.favCount.hidden = favCount === 0;

    const editCount = Object.keys(state.edits).length;
    el.editsBadge.textContent = String(editCount);
    el.editsBadge.hidden = editCount === 0;
    el.editedSongsCount.textContent = `${editCount} lagu`;
  }

  function setStatus(mode, label) {
    el.offlineStatus.classList.remove('ready', 'offline');
    if (mode) el.offlineStatus.classList.add(mode);
    const labelEl = el.offlineStatus.querySelector('.status-label');
    if (labelEl) labelEl.textContent = label;
    el.offlineStatus.title = label;
  }

  function setHoverAura(accent) {
    if (!el.prismBg) return;
    if (Array.isArray(accent) && accent.length >= 2) {
      el.prismBg.style.setProperty('--aura-c1', accent[0]);
      el.prismBg.style.setProperty('--aura-c2', accent[1]);
      el.prismBg.classList.add('aura-active');
    } else {
      el.prismBg.classList.remove('aura-active');
    }
  }

  function setAmbientCover(coverUrl) {
    if (coverUrl) {
      el.ambientBgImage.style.backgroundImage = `url("${coverUrl}")`;
      el.ambientBg.classList.add('active');
    } else {
      el.ambientBg.classList.remove('active');
      el.ambientBgImage.style.backgroundImage = '';
    }
  }

  function applyReaderPreferences() {
    document.documentElement.style.setProperty('--lyric-scale', String(state.fontScale));
    el.fontSizeLabel.textContent = `${Math.round(state.fontScale * 100)}%`;
    el.lyricsBody.classList.toggle('hide-id', !state.showTranslation && !state.isEditing);
    el.toggleTranslationBtn.classList.toggle('active', state.showTranslation);
    el.toggleTranslationBtn.setAttribute('aria-pressed', String(state.showTranslation));
    el.editLyricsBtn.classList.toggle('active', state.isEditing);
    el.editLyricsBtn.setAttribute('aria-pressed', String(state.isEditing));
    el.editBar.hidden = !state.isEditing;
  }

  function attachCoverFallback(container) {
    const imgs = container.querySelectorAll('.album-cover-img');
    imgs.forEach((img) => {
      img.addEventListener('error', () => {
        const parent = img.closest('.album-art');
        if (parent) parent.classList.remove('has-cover');
        img.remove();
      }, { once: true });
    });
  }

  function buildAlbumArtMarkup(meta, titleText, yearText) {
    const [c1, c2] = meta.accent || ['#4ea8de', '#1e1b4b'];
    const hasCover = Boolean(meta.cover);
    return `
      <div class="album-art${hasCover ? ' has-cover' : ''}" style="--c1: ${escapeHtml(c1)}; --c2: ${escapeHtml(c2)};">
        ${hasCover ? `<img src="${escapeHtml(meta.cover)}" alt="Cover ${escapeHtml(titleText)}" class="album-cover-img" loading="lazy" decoding="async" />` : ''}
        <span class="art-year">${escapeHtml(yearText)}</span>
        <span class="art-title">${escapeHtml(titleText)}</span>
      </div>
    `;
  }

  // Navigation & Views
  function showView(name) {
    el.homeView.hidden = name !== 'home';
    el.albumView.hidden = name !== 'album';
    el.lyricsView.hidden = name !== 'lyrics';
    window.scrollTo({ top: 0, behavior: 'instant' });
  }

  function goHome(updateHash = true) {
    state.isEditing = false;
    state.currentAlbumId = null;
    state.currentTrackNumber = null;
    setHoverAura(null);
    setAmbientCover(null);
    renderHome();
    showView('home');
    if (updateHash && location.hash) {
      history.pushState(null, '', './');
    }
  }

  function openAlbum(albumId, updateHash = true) {
    const album = state.albumsById.get(albumId);
    if (!album) {
      goHome(updateHash);
      return;
    }
    state.isEditing = false;
    state.currentAlbumId = albumId;
    state.currentTrackNumber = null;
    setHoverAura(null);
    const meta = getAlbumMeta(albumId);
    setAmbientCover(meta.cover || null);
    renderAlbumView(album);
    showView('album');
    if (updateHash) {
      history.pushState(null, '', `#album/${encodeURIComponent(albumId)}`);
    }
  }

  function openTrack(albumId, trackNumber, updateHash = true) {
    const album = state.albumsById.get(albumId);
    if (!album) {
      goHome(updateHash);
      return;
    }
    const track = album.tracks.find((t) => t.track === Number(trackNumber));
    if (!track) {
      openAlbum(albumId, updateHash);
      return;
    }
    state.isEditing = false;
    state.currentAlbumId = albumId;
    state.currentTrackNumber = track.track;
    setHoverAura(null);
    const meta = getAlbumMeta(albumId);
    setAmbientCover(meta.cover || null);
    renderLyricsView(album, track);
    showView('lyrics');
    if (updateHash) {
      history.pushState(null, '', `#lyrics/${encodeURIComponent(albumId)}/${track.track}`);
    }
  }

  function handleHashRoute() {
    const hash = location.hash.replace(/^#/, '');
    if (!hash) {
      goHome(false);
      return;
    }
    const parts = hash.split('/');
    if (parts[0] === 'album' && parts[1]) {
      openAlbum(decodeURIComponent(parts[1]), false);
      return;
    }
    if (parts[0] === 'lyrics' && parts[1] && parts[2]) {
      openTrack(decodeURIComponent(parts[1]), Number(parts[2]), false);
      return;
    }
    goHome(false);
  }

  // Rendering
  function buildAlbumCard(meta) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `album-card${meta.type === 'singles' ? ' singles-card' : ''}`;
    const [c1, c2] = meta.accent || ['#8b5cf6', '#38bdf8'];
    btn.style.setProperty('--c1', c1);
    btn.style.setProperty('--c2', c2);
    const albumData = state.albumsById.get(meta.id);
    const readyCount = albumData
      ? albumData.tracks.filter((t) => getEffectiveLyrics(meta.id, t).length > 0).length
      : 0;
    const labelCount = meta.type === 'singles'
      ? `${meta.track_count} single`
      : `${meta.track_count} track`;

    btn.innerHTML = `
      ${buildAlbumArtMarkup(meta, meta.title, meta.year)}
      <div class="album-info">
        <span class="album-name">${escapeHtml(meta.title)}</span>
        <span class="album-meta">${escapeHtml(meta.year)} · ${labelCount}${readyCount > 0 ? ` · ${readyCount}/${meta.track_count} lirik` : ''}</span>
      </div>
    `;
    attachCoverFallback(btn);
    btn.addEventListener('mouseenter', () => setHoverAura(meta.accent));
    btn.addEventListener('mouseleave', () => setHoverAura(null));
    btn.addEventListener('focus', () => setHoverAura(meta.accent));
    btn.addEventListener('blur', () => setHoverAura(null));
    btn.addEventListener('click', () => openAlbum(meta.id));
    return btn;
  }

  function buildTrackRow(album, track, showAlbumSub = false) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'track-row';
    const displayTitle = formatTitle(track);
    const fav = isFavorite(album.id, track.track);
    const edited = hasCustomEdit(album.id, track.track);
    const lyrics = getEffectiveLyrics(album.id, track);
    const hasLyrics = lyrics.length > 0;
    const isInstrumental =
      hasLyrics &&
      lyrics.length === 1 &&
      /^\[instrumental\]$/i.test((lyrics[0].romaji || '').trim());

    let pillHtml = '<span class="track-pill empty">Belum ada</span>';
    if (isInstrumental) {
      pillHtml = '<span class="track-pill inst">Instrumental</span>';
    } else if (hasLyrics) {
      pillHtml = `<span class="track-pill">${lyrics.length} baris</span>`;
    }

    const subText = showAlbumSub
      ? `${album.title} · ${track.year || album.year}`
      : track.year
        ? `Rilis ${track.year}`
        : '';

    btn.innerHTML = `
      <span class="track-num">${String(track.track).padStart(2, '0')}</span>
      <span class="track-main">
        <span class="track-title" style="display:block">${escapeHtml(displayTitle)}</span>
        ${subText ? `<span class="track-sub" style="display:block">${escapeHtml(subText)}</span>` : ''}
      </span>
      <span class="track-right">
        ${edited ? '<span class="track-pill edited">Diedit</span>' : ''}
        ${fav ? '<span class="track-heart" aria-label="Favorit"><svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg></span>' : ''}
        ${pillHtml}
      </span>
    `;
    btn.addEventListener('click', () => openTrack(album.id, track.track));
    return btn;
  }

  function normalizeSearchText(str) {
    return String(str || '')
      .normalize('NFKC')
      .toLowerCase()
      .replace(/[〜~–—\-'"’‘“”!?.,()[\]{}/:;_+]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function matchesSongTitle(track, normalizedQuery) {
    if (!normalizedQuery) return false;
    const origNorm = normalizeSearchText(track.title_original);
    const romNorm = normalizeSearchText(track.title_romaji);
    const combinedNorm = `${origNorm} ${romNorm}`.trim();
    if (
      origNorm.includes(normalizedQuery) ||
      romNorm.includes(normalizedQuery) ||
      combinedNorm.includes(normalizedQuery)
    ) {
      return true;
    }
    const queryCompact = normalizedQuery.replace(/\s+/g, '');
    if (queryCompact) {
      return (
        origNorm.replace(/\s+/g, '').includes(queryCompact) ||
        romNorm.replace(/\s+/g, '').includes(queryCompact) ||
        combinedNorm.replace(/\s+/g, '').includes(queryCompact)
      );
    }
    return false;
  }

  function renderHome() {
    const rawQuery = state.searchQuery.trim();
    const normQuery = normalizeSearchText(rawQuery);
    const isSearching = normQuery.length > 0;

    el.tabBtns.forEach((btn) => {
      const active = btn.dataset.filter === state.filter;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', String(active));
    });
    el.favFilterBtn.setAttribute('aria-pressed', String(state.filter === 'favorites'));

    if (isSearching) {
      const matchedTracks = state.allTracks.filter(({ track }) =>
        matchesSongTitle(track, normQuery)
      );

      el.searchResultsSection.hidden = false;
      el.searchResultsTitle.textContent = `Hasil untuk "${rawQuery}"`;
      el.searchResultsCount.textContent = `${matchedTracks.length} lagu`;
      el.searchResultsList.innerHTML = '';

      if (matchedTracks.length === 0) {
        el.searchResultsList.innerHTML = `
          <div class="empty-state">
            <strong>Tidak ditemukan lagu yang cocok</strong>
            Coba cari berdasarkan judul lagu dalam Kanji, Romaji, atau Bahasa Inggris.
          </div>
        `;
      } else {
        matchedTracks.slice(0, 60).forEach(({ album, track }) => {
          el.searchResultsList.appendChild(buildTrackRow(album, track, true));
        });
      }
    } else {
      el.searchResultsSection.hidden = true;
    }

    const showFavs = state.filter === 'favorites' && !isSearching;
    el.favoritesSection.hidden = !showFavs;
    if (showFavs) {
      const favTracks = state.allTracks.filter(({ album, track }) =>
        isFavorite(album.id, track.track)
      );
      el.favoritesMeta.textContent = `${favTracks.length} lagu`;
      el.favoritesList.innerHTML = '';
      if (favTracks.length === 0) {
        el.favoritesList.innerHTML = `
          <div class="empty-state">
            <strong>Belum ada lagu favorit</strong>
            Buka lirik lagu mana saja lalu tekan ikon hati untuk menyimpannya di sini.
          </div>
        `;
      } else {
        favTracks.forEach(({ album, track }) => {
          el.favoritesList.appendChild(buildTrackRow(album, track, true));
        });
      }
    }

    const studioMetas = state.albumsIndex.filter((a) => a.type === 'studio');
    const extraMetas = state.albumsIndex.filter((a) => a.type === 'cw' || a.type === 'rarities');
    const singleMetas = state.albumsIndex.filter((a) => a.type === 'singles');

    el.studioSection.hidden =
      isSearching ||
      state.filter === 'extras' ||
      state.filter === 'singles' ||
      state.filter === 'favorites';
    el.extrasSection.hidden =
      isSearching ||
      state.filter === 'studio' ||
      state.filter === 'singles' ||
      state.filter === 'favorites';
    el.singlesSection.hidden =
      isSearching ||
      state.filter === 'studio' ||
      state.filter === 'extras' ||
      state.filter === 'favorites';

    el.studioGrid.innerHTML = '';
    studioMetas.forEach((meta) => el.studioGrid.appendChild(buildAlbumCard(meta)));

    el.extrasGrid.innerHTML = '';
    extraMetas.forEach((meta) => el.extrasGrid.appendChild(buildAlbumCard(meta)));

    el.singlesGrid.innerHTML = '';
    singleMetas.forEach((meta) => el.singlesGrid.appendChild(buildAlbumCard(meta)));
  }

  function renderAlbumView(album) {
    const meta = getAlbumMeta(album.id);
    const readyCount = album.tracks.filter((t) => getEffectiveLyrics(album.id, t).length > 0).length;

    const badgeLabels = {
      studio: 'Studio Album',
      singles: 'Non-Album Singles',
      cw: 'B-Sides / c/w',
      rarities: 'Rarities'
    };
    const badgeText = badgeLabels[album.type] || 'Collection';

    el.albumHero.innerHTML = `
      ${buildAlbumArtMarkup(meta, album.title, album.year)}
      <div class="album-hero-info">
        <span class="album-hero-badge">${escapeHtml(badgeText)}</span>
        <h1 class="album-hero-title">${escapeHtml(album.title)}</h1>
        <p class="album-hero-meta">${escapeHtml(album.year)} · ${album.tracks.length} lagu · ${readyCount} lirik tersedia offline</p>
      </div>
    `;
    attachCoverFallback(el.albumHero);

    el.albumTrackMeta.textContent = `${album.tracks.length} track`;
    el.albumTrackList.innerHTML = '';
    album.tracks.forEach((track) => {
      el.albumTrackList.appendChild(buildTrackRow(album, track, false));
    });
  }

  function appendEditLineRow(idx, romajiVal, idVal) {
    const row = document.createElement('div');
    row.className = 'edit-line-row';
    row.innerHTML = `
      <span class="edit-line-idx">${idx + 1}</span>
      <div class="edit-line-fields">
        <label class="edit-field-label">
          <span>Romaji</span>
          <input type="text" class="edit-input edit-romaji" value="${escapeHtml(romajiVal)}" placeholder="Baris romaji..." />
        </label>
        <label class="edit-field-label">
          <span>Terjemahan Indonesia</span>
          <input type="text" class="edit-input edit-id" value="${escapeHtml(idVal)}" placeholder="Terjemahan Bahasa Indonesia..." />
        </label>
      </div>
      <button type="button" class="delete-line-btn" title="Hapus baris" aria-label="Hapus baris">✕</button>
    `;
    row.querySelector('.delete-line-btn').addEventListener('click', () => {
      row.remove();
      renumberEditRows();
    });
    el.lyricsBody.appendChild(row);
  }

  function renumberEditRows() {
    el.lyricsBody.querySelectorAll('.edit-line-row').forEach((row, idx) => {
      const numEl = row.querySelector('.edit-line-idx');
      if (numEl) numEl.textContent = String(idx + 1);
    });
  }

  function renderLyricsView(album, track) {
    const meta = getAlbumMeta(album.id);
    const titleText = formatTitle(track);
    const edited = hasCustomEdit(album.id, track.track);
    const lyrics = getEffectiveLyrics(album.id, track);

    el.backToAlbumLabel.textContent = album.title;

    const fav = isFavorite(album.id, track.track);
    el.lyricFavBtn.setAttribute('aria-pressed', String(fav));
    el.lyricFavLabel.textContent = fav ? 'Difavoritkan' : 'Favorit';
    if (el.spotifyBtn) {
      const spotifyQuery = `L'Arc-en-Ciel ${track.title_original}`;
      el.spotifyBtn.href = `https://open.spotify.com/search/${encodeURIComponent(spotifyQuery)}`;
    }

    el.lyricsHeader.innerHTML = `
      ${meta.cover ? `<img src="${escapeHtml(meta.cover)}" alt="" class="lyrics-mini-cover" />` : ''}
      <div class="lyrics-header-text">
        <div class="lyrics-album-crumb">
          <span>${escapeHtml(album.title)} · Track ${String(track.track).padStart(2, '0')} · ${escapeHtml(track.year || album.year)}</span>
          ${edited ? '<span class="track-pill edited">Diedit</span>' : ''}
        </div>
        <h1 class="lyrics-song-title">${escapeHtml(titleText)}</h1>
      </div>
    `;
    const miniImg = el.lyricsHeader.querySelector('.lyrics-mini-cover');
    if (miniImg) {
      miniImg.addEventListener('error', () => miniImg.remove(), { once: true });
    }

    el.lyricsBody.innerHTML = '';
    if (state.isEditing) {
      const seedLines = lyrics.length > 0 ? lyrics : [{ romaji: '', id: '' }];
      seedLines.forEach((line, idx) => appendEditLineRow(idx, line.romaji || '', line.id || ''));
    } else if (lyrics.length === 0) {
      el.lyricsBody.innerHTML = `
        <div class="empty-state">
          <strong>Lirik belum tersedia</strong>
          Klik <strong>Edit Lirik</strong> untuk menambahkan lirik secara manual.
        </div>
      `;
    } else {
      const frag = document.createDocumentFragment();
      lyrics.forEach((line) => {
        const row = document.createElement('div');
        row.className = 'lyric-line';
        const rom = line.romaji || '';
        const idText = line.id || '';
        row.innerHTML = `
          <div class="lyric-romaji">${escapeHtml(rom)}</div>
          ${idText ? `<div class="lyric-id">${escapeHtml(idText)}</div>` : ''}
        `;
        frag.appendChild(row);
      });
      el.lyricsBody.appendChild(frag);
    }

    el.resetEditsBtn.disabled = !edited;

    // Prev / Next track
    const idx = album.tracks.findIndex((t) => t.track === track.track);
    const prev = idx > 0 ? album.tracks[idx - 1] : null;
    const next = idx >= 0 && idx < album.tracks.length - 1 ? album.tracks[idx + 1] : null;

    el.prevTrackBtn.disabled = !prev;
    el.prevTrackTitle.textContent = prev ? formatTitle(prev) : 'Awal album';
    el.prevTrackBtn.onclick = prev ? () => openTrack(album.id, prev.track) : null;

    el.nextTrackBtn.disabled = !next;
    el.nextTrackTitle.textContent = next ? formatTitle(next) : 'Akhir album';
    el.nextTrackBtn.onclick = next ? () => openTrack(album.id, next.track) : null;

    applyReaderPreferences();
  }

  function getCurrentAlbumAndTrack() {
    const album = state.albumsById.get(state.currentAlbumId);
    if (!album) return { album: null, track: null };
    const track = album.tracks.find((t) => t.track === state.currentTrackNumber) || null;
    return { album, track };
  }

  function saveCurrentEdits() {
    const { album, track } = getCurrentAlbumAndTrack();
    if (!album || !track) return;

    const rows = Array.from(el.lyricsBody.querySelectorAll('.edit-line-row'));
    const nextLyrics = rows
      .map((row) => ({
        romaji: row.querySelector('.edit-romaji').value.trim(),
        id: row.querySelector('.edit-id').value.trim()
      }))
      .filter((line) => line.romaji.length > 0 || line.id.length > 0);

    if (nextLyrics.length === 0) {
      showToast('Lirik tidak boleh kosong.');
      return;
    }

    state.edits[trackKey(album.id, track.track)] = nextLyrics;
    saveEditsMap();
    state.isEditing = false;
    renderLyricsView(album, track);
    showToast('Perubahan lirik disimpan offline.');
  }

  function resetCurrentEdits() {
    const { album, track } = getCurrentAlbumAndTrack();
    if (!album || !track) return;
    const key = trackKey(album.id, track.track);
    if (!state.edits[key]) {
      state.isEditing = false;
      renderLyricsView(album, track);
      return;
    }
    delete state.edits[key];
    saveEditsMap();
    state.isEditing = false;
    renderLyricsView(album, track);
    showToast('Lirik dikembalikan ke default.');
  }

  // Backup Export / Import
  function openBackupModal() {
    updateBadges();
    el.backupModal.hidden = false;
  }

  function closeBackupModal() {
    el.backupModal.hidden = true;
  }

  function exportEditsJson() {
    const payload = {
      version: 1,
      exported_at: new Date().toISOString(),
      edits: state.edits
    };
    const jsonText = JSON.stringify(payload, null, 2);
    const blob = new Blob([jsonText], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const datePart = new Date().toISOString().slice(0, 10);
    const a = document.createElement('a');
    a.href = url;
    a.download = `larc-lyrics-edits-${datePart}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    showToast(`Exported ${Object.keys(state.edits).length} lagu koreksi.`);
  }

  function importEditsFile(file) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result || ''));
        const editsObj = parsed && typeof parsed === 'object' && parsed.edits && typeof parsed.edits === 'object'
          ? parsed.edits
          : parsed;

        if (!editsObj || typeof editsObj !== 'object' || Array.isArray(editsObj)) {
          throw new Error('Format JSON tidak valid');
        }

        let importedCount = 0;
        for (const [key, lines] of Object.entries(editsObj)) {
          if (!/^[^:]+:\d+$/.test(key) || !Array.isArray(lines)) continue;
          const cleanLines = lines
            .filter((ln) => ln && typeof ln === 'object' && (typeof ln.romaji === 'string' || typeof ln.id === 'string'))
            .map((ln) => ({
              romaji: String(ln.romaji || '').trim(),
              id: String(ln.id || '').trim()
            }))
            .filter((ln) => ln.romaji.length > 0 || ln.id.length > 0);
          if (cleanLines.length > 0) {
            state.edits[key] = cleanLines;
            importedCount += 1;
          }
        }

        if (importedCount === 0) {
          showToast('Tidak ada data koreksi valid di file JSON.');
          return;
        }

        saveEditsMap();
        // Refresh current active view
        if (!el.lyricsView.hidden) {
          const { album, track } = getCurrentAlbumAndTrack();
          if (album && track) renderLyricsView(album, track);
        } else if (!el.albumView.hidden) {
          const album = state.albumsById.get(state.currentAlbumId);
          if (album) renderAlbumView(album);
        } else {
          renderHome();
        }
        showToast(`Berhasil import koreksi untuk ${importedCount} lagu.`);
      } catch {
        showToast('Gagal membaca file JSON koreksi.');
      } finally {
        el.importFileInput.value = '';
      }
    };
    reader.readAsText(file);
  }

  // Events
  function bindEvents() {
    el.brandBtn.addEventListener('click', () => {
      state.filter = 'all';
      goHome();
    });

    el.favFilterBtn.addEventListener('click', () => {
      state.filter = state.filter === 'favorites' ? 'all' : 'favorites';
      state.searchQuery = '';
      el.searchInput.value = '';
      el.clearSearchBtn.hidden = true;
      goHome();
    });

    el.backupBtn.addEventListener('click', openBackupModal);
    el.closeBackupModalBtn.addEventListener('click', closeBackupModal);
    el.backupModal.addEventListener('click', (e) => {
      if (e.target === el.backupModal) closeBackupModal();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !el.backupModal.hidden) closeBackupModal();
    });

    el.exportEditsBtn.addEventListener('click', exportEditsJson);
    el.importEditsBtn.addEventListener('click', () => el.importFileInput.click());
    el.importFileInput.addEventListener('change', (e) => {
      const file = e.target.files && e.target.files[0];
      importEditsFile(file);
    });

    el.searchInput.addEventListener('input', () => {
      state.searchQuery = el.searchInput.value;
      el.clearSearchBtn.hidden = state.searchQuery.length === 0;
      renderHome();
    });

    el.clearSearchBtn.addEventListener('click', () => {
      state.searchQuery = '';
      el.searchInput.value = '';
      el.clearSearchBtn.hidden = true;
      renderHome();
      el.searchInput.focus();
    });

    el.tabBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        state.filter = btn.dataset.filter;
        renderHome();
      });
    });

    el.backToHomeBtn.addEventListener('click', () => goHome());

    el.backToAlbumBtn.addEventListener('click', () => {
      if (state.currentAlbumId) {
        openAlbum(state.currentAlbumId);
      } else {
        goHome();
      }
    });

    el.lyricFavBtn.addEventListener('click', () => {
      if (!state.currentAlbumId || state.currentTrackNumber === null) return;
      toggleFavorite(state.currentAlbumId, state.currentTrackNumber);
      const fav = isFavorite(state.currentAlbumId, state.currentTrackNumber);
      el.lyricFavBtn.setAttribute('aria-pressed', String(fav));
      el.lyricFavLabel.textContent = fav ? 'Difavoritkan' : 'Favorit';
    });

    el.toggleTranslationBtn.addEventListener('click', () => {
      state.showTranslation = !state.showTranslation;
      saveJson(SHOW_ID_KEY, state.showTranslation);
      applyReaderPreferences();
    });

    el.editLyricsBtn.addEventListener('click', () => {
      const { album, track } = getCurrentAlbumAndTrack();
      if (!album || !track) return;
      state.isEditing = !state.isEditing;
      renderLyricsView(album, track);
    });

    el.addLineBtn.addEventListener('click', () => {
      const nextIdx = el.lyricsBody.querySelectorAll('.edit-line-row').length;
      appendEditLineRow(nextIdx, '', '');
      const lastInput = el.lyricsBody.querySelector('.edit-line-row:last-child .edit-romaji');
      if (lastInput) lastInput.focus();
    });

    el.saveEditsBtn.addEventListener('click', saveCurrentEdits);
    el.resetEditsBtn.addEventListener('click', resetCurrentEdits);
    el.cancelEditsBtn.addEventListener('click', () => {
      const { album, track } = getCurrentAlbumAndTrack();
      state.isEditing = false;
      if (album && track) renderLyricsView(album, track);
    });

    el.fontDownBtn.addEventListener('click', () => {
      state.fontScale = clamp(state.fontScale - 0.1, 0.8, 1.5);
      saveJson(FONT_SCALE_KEY, state.fontScale);
      applyReaderPreferences();
    });

    el.fontUpBtn.addEventListener('click', () => {
      state.fontScale = clamp(state.fontScale + 0.1, 0.8, 1.5);
      saveJson(FONT_SCALE_KEY, state.fontScale);
      applyReaderPreferences();
    });

    window.addEventListener('hashchange', handleHashRoute);
    window.addEventListener('online', () => setStatus('ready', 'Siap Offline'));
    window.addEventListener('offline', () => setStatus('offline', 'Mode Offline'));
  }

  // Data Loading
  async function loadAllData() {
    const res = await fetch('./data/albums.json');
    if (!res.ok) throw new Error('Gagal memuat data/albums.json');
    state.albumsIndex = await res.json();

    const albumResults = await Promise.all(
      state.albumsIndex.map(async (meta) => {
        const albumRes = await fetch(meta.data_file);
        if (!albumRes.ok) throw new Error(`Gagal memuat ${meta.data_file}`);
        return albumRes.json();
      })
    );

    state.albumsById.clear();
    state.allTracks = [];
    albumResults.forEach((album) => {
      state.albumsById.set(album.id, album);
      album.tracks.forEach((track) => {
        state.allTracks.push({ album, track });
      });
    });
  }

  // Service Worker Registration
  async function registerServiceWorker() {
    if (!('serviceWorker' in navigator)) {
      setStatus(navigator.onLine ? '' : 'offline', navigator.onLine ? 'Online' : 'Offline');
      return;
    }

    try {
      const reg = await navigator.serviceWorker.register('./sw.js', { scope: './' });
      const updateReady = () => {
        if (navigator.onLine) {
          setStatus('ready', 'Siap Offline');
        } else {
          setStatus('offline', 'Mode Offline');
        }
      };

      if (reg.active) {
        updateReady();
      } else {
        setStatus('', 'Menyimpan...');
      }

      reg.addEventListener('updatefound', () => {
        const worker = reg.installing;
        if (!worker) return;
        worker.addEventListener('statechange', () => {
          if (worker.state === 'activated' || worker.state === 'installed') {
            updateReady();
          }
        });
      });

      navigator.serviceWorker.ready.then(updateReady);
    } catch {
      setStatus('', 'SW nonaktif');
    }
  }

  // Init
  async function init() {
    bindEvents();
    updateBadges();
    applyReaderPreferences();

    try {
      await loadAllData();
      handleHashRoute();
    } catch (err) {
      el.studioGrid.innerHTML = `
        <div class="empty-state">
          <strong>Gagal memuat data album</strong>
          Pastikan aplikasi dibuka melalui server lokal (HTTP/HTTPS) atau GitHub Pages.
        </div>
      `;
      console.error(err);
    }

    registerServiceWorker();
  }

  init();
})();

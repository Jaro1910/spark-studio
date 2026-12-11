
function getCurrentPodcastId() {
  return document.getElementById('podcast-select').value || null;
}


let currentPipelineMode = 'dialog';

function getCurrentPipelineMode() {
  return currentPipelineMode;
}

function activeTabsNav() {
  const navByMode = {
    dialog: 'tabs',
    narration: 'tabs-narration',
    reels: 'tabs-reels',
    wan_audio: 'tabs-wan-audio',
    api_video: 'tabs-api-video',
    reklamy: 'tabs-reklamy',
    film: 'tabs-film',
  };
  return document.getElementById(navByMode[currentPipelineMode] || 'tabs');
}

function setPipelineMode(mode) {
  currentPipelineMode = mode;
  document.getElementById('tabs').style.display = mode === 'dialog' ? '' : 'none';
  document.getElementById('tabs-narration').style.display = mode === 'narration' ? '' : 'none';
  document.getElementById('tabs-reels').style.display = mode === 'reels' ? '' : 'none';
  document.getElementById('tabs-wan-audio').style.display = mode === 'wan_audio' ? '' : 'none';
  document.getElementById('tabs-api-video').style.display = mode === 'api_video' ? '' : 'none';
  document.getElementById('tabs-reklamy').style.display = mode === 'reklamy' ? '' : 'none';
  document.getElementById('reklamy-memory').style.display = mode === 'reklamy' ? '' : 'none';
  document.getElementById('tabs-film').style.display = mode === 'film' ? '' : 'none';
  refreshPodcastList();
  const defaultTabByMode = { reels: 'r1', narration: 'f1n', wan_audio: 'w1',
                             api_video: 'a1', reklamy: 'k1', film: 'm0', dialog: 'f1' };
  showTab(defaultTabByMode[mode] || 'f1');
}

document.getElementById('pipeline-mode-select').addEventListener('change', (e) => {
  setPipelineMode(e.target.value);
});


function showTab(tabKey) {
  for (const tab of activeTabsNav().querySelectorAll('.tab')) {
    tab.classList.toggle('tab--active', tab.dataset.tab === tabKey);
  }
  for (const panel of document.querySelectorAll('.panel')) {
    panel.classList.toggle('panel--active', panel.id === `panel-${tabKey}`);
  }
  const handlers = Panels[tabKey];
  if (handlers && handlers.onShow) {
    handlers.onShow(getCurrentPodcastId());
  }
}

document.getElementById('tabs').addEventListener('click', (e) => {
  const btn = e.target.closest('.tab');
  if (!btn) return;
  showTab(btn.dataset.tab);
});

document.getElementById('tabs-narration').addEventListener('click', (e) => {
  const btn = e.target.closest('.tab');
  if (!btn) return;
  showTab(btn.dataset.tab);
});

document.getElementById('tabs-reels').addEventListener('click', (e) => {
  const btn = e.target.closest('.tab');
  if (!btn) return;
  showTab(btn.dataset.tab);
});

document.getElementById('tabs-wan-audio').addEventListener('click', (e) => {
  const btn = e.target.closest('.tab');
  if (!btn) return;
  showTab(btn.dataset.tab);
});

document.getElementById('tabs-api-video').addEventListener('click', (e) => {
  const btn = e.target.closest('.tab');
  if (!btn) return;
  showTab(btn.dataset.tab);
});

document.getElementById('tabs-reklamy').addEventListener('click', (e) => {
  const btn = e.target.closest('.tab');
  if (!btn) return;
  showTab(btn.dataset.tab);
});

document.getElementById('tabs-film').addEventListener('click', (e) => {
  const btn = e.target.closest('.tab');
  if (!btn) return;
  showTab(btn.dataset.tab);
});


async function refreshPodcastList(selectAfter) {
  const select = document.getElementById('podcast-select');
  const previous = selectAfter || select.value;
  try {
    const items = currentPipelineMode === 'reels'
      ? await Api.reelsEpisodes()
      : currentPipelineMode === 'wan_audio'
      ? await Api.wanAudioEpisodes()
      : currentPipelineMode === 'api_video'
      ? await Api.apiVideoEpisodes()
      : currentPipelineMode === 'reklamy'
      ? await Api.reklamyEpisodes()
      : currentPipelineMode === 'film'
      ? await Api.filmEpisodes()
      : await Api.podcasts();
    select.innerHTML = '<option value="">— wybierz —</option>' +
      items.map(p => `<option value="${escapeHtml(p)}">${escapeHtml(p)}</option>`).join('');
    if (previous && items.includes(previous)) {
      select.value = previous;
    }
  } catch (err) {
    toastError(err);
  }
}

document.getElementById('podcast-refresh').addEventListener('click', () => refreshPodcastList());

document.getElementById('podcast-select').addEventListener('change', (e) => {
  const podcastId = e.target.value || null;
  const activeKeys = new Set(
    [...activeTabsNav().querySelectorAll('.tab')].map(b => b.dataset.tab));
  for (const key of Object.keys(Panels)) {
    if (activeKeys.has(key) && Panels[key].onPodcastChange) {
      Panels[key].onPodcastChange(podcastId);
    }
  }
});

async function selectNewPodcast(podcastId) {
  await refreshPodcastList(podcastId);
  const select = document.getElementById('podcast-select');
  select.value = podcastId;
  select.dispatchEvent(new Event('change'));
}


async function refreshApiStatus() {
  const dot = document.getElementById('api-status');
  const ok = await Api.ping();
  dot.className = `status-dot status-dot--${ok ? 'ok' : 'error'}`;
  dot.title = ok ? 'API odpowiada' : 'API nie odpowiada — sprawdź adres i czy backend działa';
}

document.getElementById('api-base-url').addEventListener('change', refreshApiStatus);


window.addEventListener('DOMContentLoaded', () => {
  refreshApiStatus();
  refreshPodcastList();
  setInterval(refreshApiStatus, 15000);
});

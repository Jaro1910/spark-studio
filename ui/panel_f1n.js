(function () {
  const container = document.getElementById('panel-f1n');

  async function loadScenesPreview(podcastId) {
    try {
      const artifacts = await Api.artifacts(podcastId);
      const hasScenes = artifacts.scenario.some(f => f.name === 'scenes.json');
      if (!hasScenes) return null;
      const entry = artifacts.scenario.find(f => f.name === 'scenes.json');
      const res = await fetch(`${apiBaseUrl()}/files/${podcastId}/scenario/scenes.json`, { cache: 'no-store' });
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  function renderScenesPreview(data) {
    const wrap = document.createElement('div');
    if (!data || !data.scenes || !data.scenes.length) {
      wrap.innerHTML = '<div class="field-hint">Brak scen jeszcze wygenerowanych.</div>';
      return wrap;
    }
    const wordCount = (data.narration_full_text || '').split(/\s+/).filter(Boolean).length;
    wrap.innerHTML = `
      <div class="field-hint" style="margin-bottom:8px;">
        ${data.scenes.length} scen, ${wordCount} słów w narracji.
      </div>
      <div class="file-list">
        ${data.scenes.map(s => `
          <div class="file-row">
            <span class="file-row__name">scena ${s.scene_index}: ${escapeHtml(s.text)}</span>
          </div>
        `).join('')}
      </div>
    `;
    return wrap;
  }

  async function render(podcastId) {
    container.innerHTML = '';

    const infoCard = makeCard('F1n — Narracja');
    infoCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Jedno wywołanie LLM na cały esej → narracja 2-3 min, podzielona programistycznie na zdania-sceny. Następny krok: F3n (TTS na poziomie scen głównych) — podział na pod-fragmenty ~5s odbywa się PÓŹNIEJ, w zakładce F4n · Podział, na podstawie zmierzonej długości audio.',
    }));
    container.appendChild(infoCard);

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku.',
      }));
      return;
    }

    const runCard = makeCard('Uruchom F1n');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f1n-run">Run F1n</button>
      <span id="f1n-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f1n-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const previewCard = makeCard('Podgląd narracji i scen');
    const previewBody = document.createElement('div');
    previewBody.id = 'f1n-preview-body';
    previewBody.innerHTML = '<div class="field-hint">Wczytywanie…</div>';
    previewCard.appendChild(previewBody);
    container.appendChild(previewCard);

    async function refreshPreview() {
      const data = await loadScenesPreview(podcastId);
      previewBody.innerHTML = '';
      previewBody.appendChild(renderScenesPreview(data));
    }
    refreshPreview();

    const runButton = document.getElementById('f1n-run');
    const statusSpan = document.getElementById('f1n-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('F1n zakończone — narracja wygenerowana.', 'ok');
        refreshPreview();
      } else {
        toastError(new Error(job.error || 'F1n zakończone błędem — sprawdź log subprocesu.'));
      }
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F1n', podcastId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) {
        setBusy(runButton, false);
        return;
      }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    })();

    runButton.addEventListener('click', async (e) => {
      const button = e.target;
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const job = await runPhaseAndPoll('F1n', podcastId, {}, (j) => {
          statusSpan.innerHTML = statusTag(j.status);
          updateLogBox(log, j);
        });
        handleJobOutcome(job);
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });
  }

  registerPanel('f1n', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();

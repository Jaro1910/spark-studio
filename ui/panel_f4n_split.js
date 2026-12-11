(function () {
  const container = document.getElementById('panel-f4n_split');

  async function loadScenes(podcastId) {
    try {
      const res = await fetch(`${apiBaseUrl()}/files/${podcastId}/scenario/scenes.json`, { cache: 'no-store' });
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  function renderSubscenesPreview(data) {
    const wrap = document.createElement('div');
    if (!data || !data.scenes || !data.scenes.length) {
      wrap.innerHTML = '<div class="field-hint">Brak scen — odpal najpierw F1n/F3n.</div>';
      return wrap;
    }
    wrap.innerHTML = `
      <div class="file-list">
        ${data.scenes.map(s => `
          <div class="file-row" style="flex-direction:column; align-items:flex-start; gap:4px;">
            <span class="file-row__name mono">scena ${s.scene_index} (duration_s=${s.duration_s != null ? s.duration_s.toFixed(2) : '?'})</span>
            ${s.subscenes && s.subscenes.length ? `
              <div class="field-hint" style="margin:0;">
                ${s.subscenes.map(sub => `pod-fragment ${sub.subscene_index}: ${escapeHtml(sub.text_fragment)}`).join('<br>')}
              </div>
            ` : '<span class="field-hint" style="margin:0;">— brak pod-fragmentów —</span>'}
          </div>
        `).join('')}
      </div>
    `;
    return wrap;
  }

  async function render(podcastId) {
    container.innerHTML = '';

    const infoCard = makeCard('F4n · Podział na pod-fragmenty');
    infoCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Dzieli tekst każdej sceny na pod-fragmenty ~5s, na podstawie ZMIERZONEGO duration_s z F3n (target_n = ceil(duration_s / 5s)). LLM dzieli semantycznie po naturalnych granicach frazy; jeśli zawiedzie (zła liczba fragmentów, zgubione słowo), automatyczny fallback na podział proporcjonalny po słowach. WYMAGA, żeby F3n było już zrobione (duration_s musi istnieć).',
    }));
    container.appendChild(infoCard);

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku.',
      }));
      return;
    }

    const runCard = makeCard('Uruchom F4n · Podział');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f4nsplit-run">Run F4n · Podział</button>
      <span id="f4nsplit-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f4nsplit-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const previewCard = makeCard('Podgląd pod-fragmentów');
    const previewBody = document.createElement('div');
    previewBody.id = 'f4nsplit-preview-body';
    previewBody.innerHTML = '<div class="field-hint">Wczytywanie…</div>';
    previewCard.appendChild(previewBody);
    container.appendChild(previewCard);

    async function refreshPreview() {
      const data = await loadScenes(podcastId);
      previewBody.innerHTML = '';
      previewBody.appendChild(renderSubscenesPreview(data));
    }
    refreshPreview();

    const runButton = document.getElementById('f4nsplit-run');
    const statusSpan = document.getElementById('f4nsplit-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('F4n · Podział zakończony.', 'ok');
        refreshPreview();
      } else {
        toastError(new Error(job.error || 'F4n · Podział zakończony błędem — sprawdź log subprocesu.'));
      }
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F4n_split', podcastId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    })();

    runButton.addEventListener('click', async (e) => {
      const button = e.target;
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const job = await runPhaseAndPoll('F4n_split', podcastId, {}, (j) => {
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

  registerPanel('f4n_split', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();

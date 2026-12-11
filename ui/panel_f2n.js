(function () {
  const container = document.getElementById('panel-f2n');

  async function loadScenes(podcastId) {
    try {
      const res = await fetch(`${apiBaseUrl()}/files/${podcastId}/scenario/scenes.json`, { cache: 'no-store' });
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  function renderVisualDescriptions(data) {
    const wrap = document.createElement('div');
    if (!data || !data.scenes || !data.scenes.length) {
      wrap.innerHTML = '<div class="field-hint">Brak scen — odpal najpierw F1n/F3n/F4n_split.</div>';
      return wrap;
    }
    const rows = [];
    for (const s of data.scenes) {
      if (!s.subscenes || !s.subscenes.length) {
        rows.push(`
          <div class="file-row" style="flex-direction:column; align-items:flex-start; gap:4px;">
            <span class="file-row__name mono">scena ${s.scene_index}</span>
            <span class="field-hint" style="margin:0;">— brak pod-fragmentów, odpal F4n · Podział —</span>
          </div>
        `);
        continue;
      }
      for (const sub of s.subscenes) {
        rows.push(`
          <div class="file-row" style="flex-direction:column; align-items:flex-start; gap:4px;">
            <span class="file-row__name mono">scena ${s.scene_index} / pod-fragment ${sub.subscene_index}</span>
            <span class="field-hint" style="margin:0;">tekst: ${escapeHtml(sub.text_fragment)}</span>
            <span class="field-hint" style="margin:0; color: var(--text);">
              opis wizualny: ${sub.visual_description ? escapeHtml(sub.visual_description) : '— brak —'}
            </span>
          </div>
        `);
      }
    }
    wrap.innerHTML = `<div class="file-list">${rows.join('')}</div>`;
    return wrap;
  }

  async function render(podcastId) {
    container.innerHTML = '';

    const infoCard = makeCard('F2n — Opisy wizualne per pod-fragment');
    infoCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Dla każdego pod-fragmentu (~5s, z F4n · Podział) osobne wywołanie LLM — opis CO WIDAĆ w tym fragmencie, z kontekstem całego zdania macierzystego, BEZ starania się o płynną kontynuację między pod-fragmentami (każdy dostanie własny, niezależny keyframe). Zero gadających głów — opis sceny, nie portretu. WYMAGA, żeby F4n · Podział było już zrobione.',
    }));
    container.appendChild(infoCard);

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku.',
      }));
      return;
    }

    const runCard = makeCard('Uruchom F2n');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f2n-run">Run F2n</button>
      <span id="f2n-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f2n-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const previewCard = makeCard('Podgląd opisów wizualnych');
    const previewBody = document.createElement('div');
    previewBody.id = 'f2n-preview-body';
    previewBody.innerHTML = '<div class="field-hint">Wczytywanie…</div>';
    previewCard.appendChild(previewBody);
    container.appendChild(previewCard);

    async function refreshPreview() {
      const data = await loadScenes(podcastId);
      previewBody.innerHTML = '';
      previewBody.appendChild(renderVisualDescriptions(data));
    }
    refreshPreview();

    const runButton = document.getElementById('f2n-run');
    const statusSpan = document.getElementById('f2n-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('F2n zakończone — opisy wizualne wygenerowane.', 'ok');
        refreshPreview();
      } else {
        toastError(new Error(job.error || 'F2n zakończone błędem — sprawdź log subprocesu.'));
      }
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F2n', podcastId, (j) => {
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
        const job = await runPhaseAndPoll('F2n', podcastId, {}, (j) => {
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

  registerPanel('f2n', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();

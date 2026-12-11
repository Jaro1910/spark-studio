(function () {
  const container = document.getElementById('panel-f4n');

  async function loadScenes(podcastId) {
    try {
      const res = await fetch(`${apiBaseUrl()}/files/${podcastId}/scenario/scenes.json`, { cache: 'no-store' });
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  function renderMotionPreview(data) {
    const wrap = document.createElement('div');
    if (!data || !data.scenes || !data.scenes.length) {
      wrap.innerHTML = '<div class="field-hint">Brak scen — odpal najpierw F1n/F3n/F4n_split/F2n/F2n_kf.</div>';
      return wrap;
    }
    const rows = [];
    for (const s of data.scenes) {
      for (const sub of (s.subscenes || [])) {
        rows.push(`
          <div class="file-row" style="flex-direction:column; align-items:flex-start; gap:4px;">
            <span class="file-row__name mono">scena ${s.scene_index} / pod-fragment ${sub.subscene_index} — efekt: ${sub.motion_effect ? escapeHtml(sub.motion_effect) : '— brak —'}</span>
            <span class="field-hint" style="margin:0;">
              ${sub.motion_prompt ? escapeHtml(sub.motion_prompt) : '— brak motion_prompt —'}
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

    let motionEffects = [];
    try {
      motionEffects = await Api.narrationMotionEffects();
    } catch (err) {
      toastError(err);
    }

    const infoCard = makeCard('F4n — Motion (VLM)');
    infoCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'VLM (qwen3-vl:32b, Ollama) ogląda keyframe pod-fragmentu + opis wizualny i w JEDNYM wywołaniu wybiera efekt ORAZ pisze JEDEN motion prompt (~5s). Bez kontynuacji między pod-fragmentami — każdy ma własny, niezależny keyframe. WYMAGA, żeby F2n/F2n_kf było już zrobione.',
    }));
    const effectsList = document.createElement('div');
    effectsList.style.display = 'flex';
    effectsList.style.flexWrap = 'wrap';
    effectsList.style.gap = '6px';
    effectsList.style.marginTop = '8px';
    effectsList.innerHTML = motionEffects.map(e =>
      `<span class="tag" title="${escapeHtml(e.label)}">${escapeHtml(e.id)}</span>`
    ).join('');
    infoCard.appendChild(effectsList);
    container.appendChild(infoCard);

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku.',
      }));
      return;
    }

    const runCard = makeCard('Uruchom F4n');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f4n-run">Run F4n</button>
      <span id="f4n-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f4n-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const previewCard = makeCard('Podgląd decyzji motion');
    const previewBody = document.createElement('div');
    previewBody.id = 'f4n-preview-body';
    previewBody.innerHTML = '<div class="field-hint">Wczytywanie…</div>';
    previewCard.appendChild(previewBody);
    container.appendChild(previewCard);

    async function refreshPreview() {
      const data = await loadScenes(podcastId);
      previewBody.innerHTML = '';
      previewBody.appendChild(renderMotionPreview(data));
    }
    refreshPreview();

    const runButton = document.getElementById('f4n-run');
    const statusSpan = document.getElementById('f4n-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('F4n zakończone.', 'ok');
        refreshPreview();
      } else {
        toastError(new Error(job.error || 'F4n zakończone błędem — sprawdź log subprocesu.'));
      }
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F4n', podcastId, (j) => {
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
        const job = await runPhaseAndPoll('F4n', podcastId, {}, (j) => {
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

  registerPanel('f4n', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();

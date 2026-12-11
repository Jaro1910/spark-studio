(function () {
  const container = document.getElementById('panel-r2');

  let currentEpisodeId = null;

  function shotTag(shot) {
    return `<span class="tag">${escapeHtml(shot || '?')}</span>`;
  }

  function render() {
    container.innerHTML = '';

    const pickCard = makeCard('Zakres biegu');
    pickCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Odcinek wybierasz w pickerze u góry. Domyślnie R2 liczy WSZYSTKICH '
        + 'zatwierdzonych kandydatów odcinka; wybór kandydata zawęża bieg do jednego '
        + '(przydatne też do policzenia niezatwierdzonego na próbę).',
    }));
    const pickRow = document.createElement('div');
    pickRow.className = 'btn-row';
    pickRow.innerHTML = `
      <select id="r2-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <button class="btn btn--icon" id="r2-refresh" title="Odśwież">⟳</button>`;
    pickCard.appendChild(pickRow);
    container.appendChild(pickCard);

    const runCard = makeCard('R2 — Opisy graficzne keyframe\u0027ów');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="r2-run">Run R2</button>
      <span id="r2-run-status"></span>`;
    runCard.appendChild(runRow);
    const log = makeLogBox('r2-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const resultsHeader = makeCard('Opisy scen');
    resultsHeader.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Opis + wielkość kadru (shot) per scena. Regeneruj pojedynczą scenę, '
        + 'jeśli wyszła słabo — reszta zostaje nietknięta.',
    }));
    container.appendChild(resultsHeader);
    const resultsList = document.createElement('div');
    resultsList.id = 'r2-results';
    container.appendChild(resultsList);

    const candidateSelect = document.getElementById('r2-candidate');
    const runButton = document.getElementById('r2-run');
    const statusSpan = document.getElementById('r2-run-status');

    async function refreshCandidateSelect() {
      const previous = candidateSelect.value;
      candidateSelect.innerHTML = '<option value="">wszyscy zatwierdzeni</option>';
      if (!currentEpisodeId) return;
      try {
        const data = await Api.reelsCandidates(currentEpisodeId);
        for (const cand of (data.candidates || [])) {
          const opt = document.createElement('option');
          opt.value = cand.id;
          const status = cand.production_status === 'approved' ? '\u2713' : cand.production_status;
          opt.textContent = `${cand.id} — ${cand.title} [${status}]`;
          candidateSelect.appendChild(opt);
        }
        if (previous) candidateSelect.value = previous;
      } catch (_) {  }
    }

    async function renderResults() {
      resultsList.innerHTML = '';
      if (!currentEpisodeId) {
        resultsList.innerHTML = '<div class="panel-empty">Wybierz odcinek Rolki w pickerze u góry.</div>';
        return;
      }
      let data;
      try {
        data = await Api.reelsCandidates(currentEpisodeId);
      } catch (err) {
        resultsList.innerHTML = `<div class="panel-empty">${escapeHtml(err.message)}</div>`;
        return;
      }
      const withVisuals = (data.candidates || []).filter(c =>
        (c.scenes || []).some(s => s.visual_description));
      if (!withVisuals.length) {
        resultsList.innerHTML = '<div class="panel-empty">Brak opisów — uruchom R2.</div>';
        return;
      }
      for (const cand of withVisuals) {
        const card = makeCard(`${cand.id} — ${cand.title}`);
        for (const scene of (cand.scenes || [])) {
          const row = document.createElement('div');
          row.className = 'field';
          const desc = scene.visual_description
            ? escapeHtml(scene.visual_description)
            : '<em>brak opisu (scena nieliczona)</em>';
          row.innerHTML = `
            <label>${escapeHtml(scene.id)} [${escapeHtml(scene.scene_intent)}] ${shotTag(scene.shot)}</label>
            <div class="field-hint">${desc}</div>
            <div class="btn-row">
              <button class="btn" data-cand="${escapeHtml(cand.id)}"
                      data-scene="${escapeHtml(scene.id)}">Regeneruj scenę</button>
            </div>`;
          card.appendChild(row);
        }
        card.addEventListener('click', async (e) => {
          const btn = e.target.closest('button[data-scene]');
          if (!btn) return;
          await startRun({ candidate_id: btn.dataset.cand, only_scene: btn.dataset.scene }, btn);
        });
        resultsList.appendChild(card);
      }
    }

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('R2 zakończone — opisy zapisane.', 'ok');
        renderResults();
      } else {
        toastError(new Error(job.error || 'R2 zakończone błędem — sprawdź log.'));
      }
    }

    async function attachToRunningR2() {
      if (!currentEpisodeId) return;
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('R2', currentEpisodeId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); statusSpan.innerHTML = ''; return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    }

    async function startRun(params, busyEl) {
      if (!currentEpisodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
      const el = busyEl || runButton;
      setBusy(el, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const job = await Api.reelsRunR2(currentEpisodeId, params);
        const finished = job.status !== 'running'
          ? job
          : await pollJobUntilDone(job.job_id, (j) => {
              statusSpan.innerHTML = statusTag(j.status);
              updateLogBox(log, j);
            });
        handleJobOutcome(finished);
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(el, false);
      }
    }

    refreshCandidateSelect();
    renderResults();
    attachToRunningR2();

    document.getElementById('r2-refresh').addEventListener('click', async () => {
      await refreshCandidateSelect();
      await renderResults();
    });

    runButton.addEventListener('click', () =>
      startRun(candidateSelect.value ? { candidate_id: candidateSelect.value } : {}));
  }

  registerPanel('r2', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();

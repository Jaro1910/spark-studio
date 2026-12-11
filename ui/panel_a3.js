(function () {
  const container = document.getElementById('panel-a3');

  let currentEpisodeId = null;

  function render() {
    container.innerHTML = '';

    const setCard = makeCard('Pula klatek (bez API)');
    setCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Keyframe losowane z folderu kultury odcinka: '
        + 'keyframes/<kultura>/ (np. keyframes/slavic/). Wrzuc tam gotowe '
        + 'klatki .png. Backend dobiera je losowo per scena, bez powtorzen. '
        + 'Nie ma kosztu API ani ustawien Gemini.',
    }));
    container.appendChild(setCard);

    const runCard = makeCard('R3P — Losowanie klatek z puli (9:16, 1 na scenę)');
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Domyślnie: losuje klatki dla wszystkich zatwierdzonych '
        + 'kandydatów odcinka (każda scena inna klatka). Wybór kandydata '
        + 'zawęża do jednego.',
    }));
    const modeRow = document.createElement('div');
    modeRow.className = 'field';
    modeRow.innerHTML = `
      <label style="display:block;margin-bottom:4px">Tryb kadru</label>
      <label style="display:block;margin-bottom:2px">
        <input type="radio" name="r3-mode" value="single" checked>
        Jeden kadr na całą rolkę (spójne ujęcie starca)
      </label>
      <label style="display:block;margin-bottom:2px">
        <input type="radio" name="r3-mode" value="cards">
        Osobny kadr na hook i na CTA, wspólny na narrację
      </label>
      <label style="display:block">
        <input type="radio" name="r3-mode" value="per-scene">
        Losuj inną klatkę per scena
      </label>`;
    runCard.appendChild(modeRow);
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <select id="r3-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <button class="btn btn--primary" id="r3-run">Losuj klatki</button>
      <button class="btn btn--icon" id="r3-refresh" title="Odśwież">⟳</button>
      <span id="r3-run-status"></span>`;
    runCard.appendChild(runRow);
    const log = makeLogBox('r3-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const galHeader = makeCard('Klatki (wylosowane z puli)');
    galHeader.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Podgląd per scena. "Regeneruj" przelosowuje tę jedną scenę '
        + '(reszta nietknięta).',
    }));
    container.appendChild(galHeader);
    const gallery = document.createElement('div');
    gallery.id = 'r3-gallery';
    container.appendChild(gallery);

    const candidateSelect = document.getElementById('r3-candidate');
    const runButton = document.getElementById('r3-run');
    const statusSpan = document.getElementById('r3-run-status');

    async function refreshCandidateSelect() {
      const previous = candidateSelect.value;
      candidateSelect.innerHTML = '<option value="">wszyscy zatwierdzeni</option>';
      if (!currentEpisodeId) return;
      try {
        const data = await Api.apiVideoCandidates(currentEpisodeId);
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

    async function renderGallery() {
      gallery.innerHTML = '';
      if (!currentEpisodeId) {
        gallery.innerHTML = '<div class="panel-empty">Wybierz odcinek Rolki w pickerze u góry.</div>';
        return;
      }
      let data;
      try {
        data = await Api.apiVideoCandidates(currentEpisodeId);
      } catch (err) {
        gallery.innerHTML = `<div class="panel-empty">${escapeHtml(err.message)}</div>`;
        return;
      }
      const withImages = (data.candidates || []).filter(c =>
        (c.scenes || []).some(s => s.has_keyframe));
      if (!withImages.length) {
        gallery.innerHTML = '<div class="panel-empty">Brak keyframes — uruchom R3.</div>';
        return;
      }
      for (const cand of withImages) {
        const card = makeCard(`${cand.id} — ${cand.title}`);
        for (const scene of (cand.scenes || [])) {
          const row = document.createElement('div');
          row.className = 'field';
          const imgHtml = scene.has_keyframe
            ? `<img src="${Api.apiVideoKeyframeUrl(currentEpisodeId, cand.id, scene.id)}"
                    alt="${escapeHtml(scene.id)}"
                    style="max-width:220px;border-radius:6px;display:block;margin:4px 0;">`
            : '<em>brak obrazu</em>';
          row.innerHTML = `
            <label>${escapeHtml(scene.id)} [${escapeHtml(scene.scene_intent)}]
              <span class="tag">${escapeHtml(scene.shot || '?')}</span></label>
            ${imgHtml}
            <div class="btn-row">
              <button class="btn" data-cand="${escapeHtml(cand.id)}"
                      data-scene="${escapeHtml(scene.id)}">Regeneruj</button>
            </div>`;
          card.appendChild(row);
        }
        card.addEventListener('click', async (e) => {
          const btn = e.target.closest('button[data-scene]');
          if (!btn) return;
          await startRun({ candidate_id: btn.dataset.cand, only_scene: btn.dataset.scene }, btn);
        });
        gallery.appendChild(card);
      }
    }

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('R3 zakończone — keyframes gotowe.', 'ok');
        renderGallery();
      } else {
        toastError(new Error(job.error || 'R3 zakończone błędem — sprawdź log.'));
      }
    }

    async function attachToRunningR3() {
      if (!currentEpisodeId) return;
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('R3', currentEpisodeId, (j) => {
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
        const job = await Api.apiVideoRunA3(currentEpisodeId, params);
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
    renderGallery();
    attachToRunningR3();

    document.getElementById('r3-refresh').addEventListener('click', async () => {
      await refreshCandidateSelect();
      await renderGallery();
    });

    function currentMode() {
      const sel = document.querySelector('input[name="r3-mode"]:checked');
      return { mode: (sel && sel.value) || 'single' };
    }

    runButton.addEventListener('click', () => {
      const params = { ...currentMode() };
      if (candidateSelect.value) params.candidate_id = candidateSelect.value;
      startRun(params);
    });
  }

  registerPanel('a3', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();

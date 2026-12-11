(function () {
  const container = document.getElementById('panel-r5');

  let currentEpisodeId = null;

  function render() {
    container.innerHTML = '';
    buildClearCard(container, 'R5', () => currentEpisodeId, { idPrefix: 'clr-r5' });

    const pickCard = makeCard('Zakres biegu');
    pickCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Odcinek wybierasz w pickerze u góry. Wymaga R3 (keyframe) '
        + 'i R4 (duration_s) na scenach. Model VLM: config, sekcja reels_motion. '
        + 'Domyślnie: sceny bez clipów albo z nieaktualnym podziałem.',
    }));
    const pickRow = document.createElement('div');
    pickRow.className = 'btn-row';
    pickRow.innerHTML = `
      <select id="r5-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <button class="btn btn--primary" id="r5-run">Run R5</button>
      <button class="btn btn--icon" id="r5-refresh" title="Odśwież">⟳</button>
      <span id="r5-run-status"></span>`;
    pickCard.appendChild(pickRow);
    const log = makeLogBox('r5-log');
    pickCard.appendChild(log);
    container.appendChild(pickCard);

    const listHeader = makeCard('Clipy i motion prompty');
    listHeader.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Każdy clip = osobna generacja WAN z własnym keyframe\u2019em '
        + '(wariant tego samego ujęcia). "brak keyframe\u2019a" przy wariancie = '
        + 'do wygenerowania w R3 (tryb wariantów). "Regeneruj" liczy na nowo '
        + 'podział i prompty tylko tej sceny.',
    }));
    container.appendChild(listHeader);
    const list = document.createElement('div');
    list.id = 'r5-list';
    container.appendChild(list);

    const candidateSelect = document.getElementById('r5-candidate');
    const runButton = document.getElementById('r5-run');
    const statusSpan = document.getElementById('r5-run-status');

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

    async function renderList() {
      list.innerHTML = '';
      if (!currentEpisodeId) {
        list.innerHTML = '<div class="panel-empty">Wybierz odcinek Rolki w pickerze u góry.</div>';
        return;
      }
      let data;
      try {
        data = await Api.reelsCandidates(currentEpisodeId);
      } catch (err) {
        list.innerHTML = `<div class="panel-empty">${escapeHtml(err.message)}</div>`;
        return;
      }
      const withClips = (data.candidates || []).filter(c =>
        (c.scenes || []).some(s => (s.clips || []).length));
      if (!withClips.length) {
        list.innerHTML = '<div class="panel-empty">Brak clipów — uruchom R5 (po R3 i R4).</div>';
        return;
      }
      for (const cand of withClips) {
        const totalClips = (cand.scenes || [])
          .reduce((acc, s) => acc + (s.clips || []).length, 0);
        const card = makeCard(
          `${cand.id} — ${cand.title} (clipów do WAN: ${totalClips})`);
        for (const scene of (cand.scenes || [])) {
          const clips = scene.clips || [];
          if (!clips.length) continue;
          const row = document.createElement('div');
          row.className = 'field';
          const clipsHtml = clips.map((clip) => {
            const kfTag = clip.has_keyframe
              ? `<span class="tag">keyframe ✓</span>`
              : `<span class="tag">brak keyframe'a (R3 warianty)</span>`;
            return `
              <div class="field" style="margin:6px 0 6px 12px;">
                <label>${escapeHtml(clip.id)}
                  <span class="tag">${escapeHtml(clip.keyframe_variant || '?')}</span>
                  <span class="tag">${escapeHtml(String(clip.duration_s))}s</span>
                  <span class="tag">${escapeHtml(clip.camera || '?')}</span>
                  ${kfTag}</label>
                <div class="field-hint">${escapeHtml(clip.motion_prompt || '')}</div>
              </div>`;
          }).join('');
          row.innerHTML = `
            <label>${escapeHtml(scene.id)} [${escapeHtml(scene.scene_intent || '?')}]
              <span class="tag">${escapeHtml(String(scene.duration_s))}s</span>
              <span class="tag">${clips.length} clip/y</span></label>
            ${clipsHtml}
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
        list.appendChild(card);
      }
    }

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('R5 zakończone — clipy i motion prompty gotowe.', 'ok');
        renderList();
      } else {
        toastError(new Error(job.error || 'R5 zakończone błędem — sprawdź log.'));
      }
    }

    async function attachToRunningR5() {
      if (!currentEpisodeId) return;
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('R5', currentEpisodeId, (j) => {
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
        const job = await Api.reelsRunR5(currentEpisodeId, params);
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
    renderList();
    attachToRunningR5();

    document.getElementById('r5-refresh').addEventListener('click', async () => {
      await refreshCandidateSelect();
      await renderList();
    });

    runButton.addEventListener('click', () =>
      startRun(candidateSelect.value ? { candidate_id: candidateSelect.value } : {}));
  }

  registerPanel('r5', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();

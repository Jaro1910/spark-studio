(function () {
  const container = document.getElementById('panel-a7');
  let currentEpisodeId = null;

  function render() {
    container.innerHTML = '';

    const runCard = makeCard('Sklej rolkę');
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Wymaga A6 (sceny). Same sklejenie gotowych scen — model '
        + 'wygenerował już audio i napisy, więc nie ma tu upscalingu, muxowania '
        + 'ani wypalania tekstu. Parametry kodowania: config, api_video_assembly.',
    }));
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <select id="a7-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <button class="btn btn--primary" id="a7-run">Sklej</button>
      <button class="btn btn--icon" id="a7-refresh" title="Odśwież">⟳</button>
      <label><input type="checkbox" id="a7-noresume"> przebuduj istniejące</label>
      <span id="a7-status"></span>`;
    runCard.appendChild(runRow);
    const log = makeLogBox('a7-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const list = document.createElement('div');
    list.id = 'a7-list';
    container.appendChild(list);

    const candidateSelect = document.getElementById('a7-candidate');
    const runButton = document.getElementById('a7-run');
    const statusSpan = document.getElementById('a7-status');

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

    async function renderList() {
      list.innerHTML = '';
      if (!currentEpisodeId) {
        list.innerHTML = '<div class="panel-empty">Wybierz odcinek w pickerze u góry.</div>';
        return;
      }
      let data;
      try {
        data = await Api.apiVideoCandidates(currentEpisodeId);
      } catch (err) {
        list.innerHTML = `<div class="panel-empty">${escapeHtml(err.message)}</div>`;
        return;
      }
      for (const cand of (data.candidates || [])) {
        const card = makeCard(`${cand.id} — ${cand.title}`);
        const v = document.createElement('div');
        v.innerHTML = `<video controls preload="none"
            style="display:block;margin:6px 0;max-width:260px;border-radius:8px;"
            src="${Api.apiVideoFinalUrl(currentEpisodeId, cand.id)}"></video>`;
        card.appendChild(v);
        list.appendChild(card);
      }
    }

    async function startRun() {
      if (!currentEpisodeId) { toast('Wybierz odcinek w pickerze u góry.', 'warn'); return; }
      setBusy(runButton, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const job = await Api.apiVideoRunA7(currentEpisodeId, {
          candidate_id: candidateSelect.value || undefined,
          no_resume: document.getElementById('a7-noresume').checked || undefined,
        });
        const finished = job.status !== 'running' ? job
          : await pollJobUntilDone(job.job_id, (j) => {
              statusSpan.innerHTML = statusTag(j.status);
              updateLogBox(log, j);
            });
        if (finished.status === 'done') {
          toast('A7 zakończone — rolka gotowa.', 'ok');
          renderList();
        } else {
          toastError(new Error(finished.error || 'A7 zakończone błędem — sprawdź log.'));
        }
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(runButton, false);
      }
    }

    runButton.addEventListener('click', startRun);
    document.getElementById('a7-refresh').addEventListener('click', async () => {
      await refreshCandidateSelect();
      await renderList();
    });

    refreshCandidateSelect();
    renderList();
  }

  registerPanel('a7', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();

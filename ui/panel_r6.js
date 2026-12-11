(function () {
  const container = document.getElementById('panel-r6');

  let currentEpisodeId = null;

  function render() {
    container.innerHTML = '';
    buildClearCard(container, 'R6E', () => currentEpisodeId, { idPrefix: 'clr-r6e' });
    buildClearCard(container, 'R6', () => currentEpisodeId, { idPrefix: 'clr-r6' });

    const runCard = makeCard('Uruchom R6 (wideo)');
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Wymaga R5 (motion prompty) i R3 (keyframe sceny). '
        + 'Domyślnie pomija sceny, które mają już mp4 na dysku — skasuj plik, '
        + 'żeby przeliczyć.',
    }));
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <select id="r6-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <select id="r6-device">
        <option value="">karta z configu</option>
        <option value="cuda:0">cuda:0 (3090)</option>
        <option value="cuda:1">cuda:1 (3080)</option>
      </select>
      <button class="btn btn--primary" id="r6-run">Run R6</button>
      <button class="btn" id="r6-embed">Przelicz embeddingi</button>
      <button class="btn btn--icon" id="r6-refresh" title="Odśwież">⟳</button>
      <span id="r6-run-status"></span>`;
    runCard.appendChild(runRow);

    const abRow = document.createElement('div');
    abRow.className = 'btn-row';
    abRow.innerHTML = `
      <label>steps <input type="number" id="r6-steps" style="width:70px;" placeholder="config"></label>
      <label>guidance <input type="number" id="r6-guidance" step="0.1" style="width:70px;" placeholder="config"></label>
      <label>max scen <input type="number" id="r6-max" style="width:70px;" placeholder="bez limitu"></label>
      <label><input type="checkbox" id="r6-noresume"> nadpisz istniejące</label>`;
    runCard.appendChild(abRow);
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'WAN: scena dzielona na clipy, clip 2 startuje z ostatniej klatki '
        + 'clipu 1. Wymaga embeddingów umT5 (R6 dolicza brakujące sam).',
    }));
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'steps/guidance obowiązują tylko w tym biegu (test A/B, '
        + 'bez zapisu do configu). guidance <= 1.0 wyłącza negatyw w WAN.',
    }));
    const log = makeLogBox('r6-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const listHeader = makeCard('Klipy');
    listHeader.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Regeneracja idzie PER SCENA — clip 2 wychodzi z ostatniej '
        + 'klatki clipu 1, więc liczenie pojedynczego clipu rozjechałoby łańcuch.',
    }));
    container.appendChild(listHeader);
    const list = document.createElement('div');
    list.id = 'r6-list';
    container.appendChild(list);

    const candidateSelect = document.getElementById('r6-candidate');
    const deviceSelect = document.getElementById('r6-device');
    const runButton = document.getElementById('r6-run');
    const statusSpan = document.getElementById('r6-run-status');


    function runParams(extra) {
      const num = (id) => {
        const v = document.getElementById(id).value.trim();
        return v === '' ? undefined : Number(v);
      };
      return {
        candidate_id: candidateSelect.value || undefined,
        device: deviceSelect.value || undefined,
        engine: 'wan',
        steps: num('r6-steps'),
        guidance: num('r6-guidance'),
        max_clips: num('r6-max'),
        no_resume: document.getElementById('r6-noresume').checked || undefined,
        ...extra,
      };
    }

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
        list.innerHTML = '<div class="panel-empty">Brak zaplanowanych clipów — uruchom R5.</div>';
        return;
      }
      for (const cand of withClips) {
        const all = (cand.scenes || []).flatMap(s => s.clips || []);
        const done = all.filter(c => c.has_video).length;
        const card = makeCard(`${cand.id} — ${cand.title} (klipy: ${done}/${all.length})`);
        for (const scene of (cand.scenes || [])) {
          const clips = scene.clips || [];
          if (!clips.length) continue;
          const row = document.createElement('div');
          row.className = 'field';
          const clipsHtml = clips.map((clip) => {
            const video = clip.has_video
              ? `<video controls preload="none" style="display:block;margin:4px 0;max-width:200px;border-radius:6px;"
                    src="${Api.reelsClipUrl(currentEpisodeId, cand.id, clip.id)}"></video>`
              : '<em>brak klipu</em>';
            const emb = clip.has_embed ? '' : ' <span class="tag">brak embeddingu</span>';
            return `
              <div class="field" style="margin:6px 0 6px 12px;">
                <label>${escapeHtml(clip.id)}
                  <span class="tag">${escapeHtml(String(clip.duration_s))}s</span>
                  <span class="tag">${escapeHtml(clip.camera || '?')}</span>
                  <span class="tag">${clip.index === 1 ? 'z keyframe\u2019a' : 'z ostatniej klatki'}</span>
                  ${emb}</label>
                ${video}
              </div>`;
          }).join('');
          row.innerHTML = `
            <label>${escapeHtml(scene.id)} [${escapeHtml(scene.scene_intent || '?')}]
              <span class="tag">${clips.length} clip/y</span></label>
            ${clipsHtml}
            <div class="btn-row">
              <button class="btn" data-cand="${escapeHtml(cand.id)}"
                      data-scene="${escapeHtml(scene.id)}">Regeneruj scenę</button>
            </div>`;
          card.appendChild(row);
        }
        card.addEventListener('click', async (e) => {
          const btn = e.target.closest('button[data-scene]');
          if (!btn) return;
          await startRun(
            { candidate_id: btn.dataset.cand, only_scene: btn.dataset.scene, no_resume: true },
            btn,
          );
        });
        list.appendChild(card);
      }
    }

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('R6 zakończone — klipy gotowe.', 'ok');
        renderList();
      } else {
        toastError(new Error(job.error || 'R6 zakończone błędem — sprawdź log.'));
      }
    }

    async function attachToRunningR6() {
      if (!currentEpisodeId) return;
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('R6', currentEpisodeId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); statusSpan.innerHTML = ''; return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    }

    async function startRun(extra, busyEl) {
      if (!currentEpisodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
      const el = busyEl || runButton;
      setBusy(el, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const job = await Api.reelsRunR6(currentEpisodeId, runParams(extra));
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
    attachToRunningR6();

    document.getElementById('r6-refresh').addEventListener('click', async () => {
      await refreshCandidateSelect();
      await renderList();
    });

    runButton.addEventListener('click', () => startRun({}));

    document.getElementById('r6-embed').addEventListener('click', async (e) => {
      if (!currentEpisodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
      const button = e.target;
      setBusy(button, true, 'W toku…');
      try {
        const job = await Api.reelsRunR6Embed(currentEpisodeId, {
          candidate_id: candidateSelect.value || undefined,
          force_all: true,
        });
        const finished = job.status !== 'running'
          ? job
          : await pollJobUntilDone(job.job_id, (j) => {
              statusSpan.innerHTML = statusTag(j.status);
              updateLogBox(log, j);
            });
        if (finished.status === 'done') {
          toast('Embeddingi przeliczone.', 'ok');
          renderList();
        } else {
          toastError(new Error(finished.error || 'Krok embed zakończony błędem.'));
        }
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });
  }

  registerPanel('r6', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();

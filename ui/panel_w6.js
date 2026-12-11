(function () {
  const container = document.getElementById('panel-w6');

  let currentEpisodeId = null;

  function render() {
    container.innerHTML = '';
    buildWanAudioClearCard(container, 'W6', () => currentEpisodeId, { idPrefix: 'clr-w6' });

    const promptCard = makeCard('Opisz sceny (W5 — VLM)');
    promptCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Wymaga W3 (keyframe sceny). Opis NIE wspomina o ustach/mowie — '
        + 'to niesie wyłącznie plik audio z W4 podczas generacji S2V. '
        + 'Uruchom to PRZED "Uruchom W6", jeśli sceny nie mają jeszcze opisu.',
    }));
    const promptRow = document.createElement('div');
    promptRow.className = 'btn-row';
    promptRow.innerHTML = `
      <button class="btn" id="w5-run">Opisz sceny (W5)</button>
      <span id="w5-run-status"></span>`;
    promptCard.appendChild(promptRow);
    const promptLog = makeLogBox('w5-log');
    promptCard.appendChild(promptLog);
    container.appendChild(promptCard);

    const runCard = makeCard('Uruchom W6 (wideo S2V)');
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Wymaga W5 (opis sceny) i W4 (audio). Jedna scena = jeden przebieg '
        + 'S2V (auto-chunking do ~14.4s w środku). Domyślnie pomija sceny, które mają '
        + 'już mp4 na dysku — skasuj plik, żeby przeliczyć.',
    }));
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <select id="w6-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <button class="btn btn--primary" id="w6-run">Run W6</button>
      <button class="btn btn--icon" id="w6-refresh" title="Odśwież">⟳</button>
      <span id="w6-run-status"></span>`;
    runCard.appendChild(runRow);

    const RESOLUTION_PRESETS = [
      ['native', '100% (704x1024, natywna)', 704, 1024],
      ['90', '90% (640x928)', 640, 928],
      ['80', '80% (560x816)', 560, 816],
      ['75', '75% (528x768)', 528, 768],
      ['70', '70% (496x720)', 496, 720],
      ['62_5', '62.5% (448x640)', 448, 640],
      ['50', '50% (352x512)', 352, 512],
    ];
    const resOptions = RESOLUTION_PRESETS
      .map(([key, label]) => `<option value="${key}">${label}</option>`).join('');

    const optRow = document.createElement('div');
    optRow.className = 'btn-row';
    optRow.innerHTML = `
      <label>max scen <input type="number" id="w6-max" style="width:70px;" placeholder="bez limitu"></label>
      <label>rozdzielczość <select id="w6-resolution">${resOptions}</select></label>
      <button class="btn btn--icon" id="w6-res-save" title="Zapisz rozdzielczość na stałe dla tego odcinka">💾 Zapisz</button>
      <span id="w6-res-status"></span>
      <label><input type="checkbox" id="w6-lora"> lightning LoRA (4 kroki/cfg 1 —
        gorsza jakość, szybciej)</label>
      <label><input type="checkbox" id="w6-noresume"> nadpisz istniejące</label>`;
    runCard.appendChild(optRow);
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Domyślnie bez LoRA: 20 kroków / cfg 6, natywna rozdzielczość '
        + '(wan_audio_video.width/height w configu). Z LoRA: 4 kroki / cfg 1, szybciej, '
        + 'gorsza jakość. Kliknij "Zapisz", żeby '
        + 'rozdzielczość obowiązywała dla KOLEJNYCH uruchomień W6 dla tego odcinka '
        + '(nie zmienia joba, który już trwa).',
    }));
    const log = makeLogBox('w6-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const listHeader = makeCard('Klipy');
    listHeader.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Regeneracja idzie per scena (jeden clip = cała scena, bez '
        + 'chainowania klatek jak w WAN-I2V).',
    }));
    container.appendChild(listHeader);
    const list = document.createElement('div');
    list.id = 'w6-list';
    container.appendChild(list);

    const candidateSelect = document.getElementById('w6-candidate');
    const runButton = document.getElementById('w6-run');
    const statusSpan = document.getElementById('w6-run-status');
    const w5Button = document.getElementById('w5-run');
    const w5StatusSpan = document.getElementById('w5-run-status');

    function runParams(extra) {
      const num = (id) => {
        const v = document.getElementById(id).value.trim();
        return v === '' ? undefined : Number(v);
      };
      const resKey = document.getElementById('w6-resolution').value;
      const preset = RESOLUTION_PRESETS.find((p) => p[0] === resKey);
      const width = (resKey !== 'native' && preset) ? preset[2] : undefined;
      const height = (resKey !== 'native' && preset) ? preset[3] : undefined;
      return {
        candidate_id: candidateSelect.value || undefined,
        max_clips: num('w6-max'),
        use_lora: document.getElementById('w6-lora').checked || undefined,
        width: width || undefined,
        height: height || undefined,
        no_resume: document.getElementById('w6-noresume').checked || undefined,
        ...extra,
      };
    }

    async function refreshCandidateSelect() {
      const previous = candidateSelect.value;
      candidateSelect.innerHTML = '<option value="">wszyscy zatwierdzeni</option>';
      if (!currentEpisodeId) return;
      try {
        const data = await Api.wanAudioCandidates(currentEpisodeId);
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
        data = await Api.wanAudioCandidates(currentEpisodeId);
      } catch (err) {
        list.innerHTML = `<div class="panel-empty">${escapeHtml(err.message)}</div>`;
        return;
      }
      const withClips = (data.candidates || []).filter(c =>
        (c.scenes || []).some(s => (s.clips || []).length));
      if (!withClips.length) {
        list.innerHTML = '<div class="panel-empty">Brak opisanych scen — uruchom "Opisz sceny (W5)" powyżej.</div>';
        return;
      }
      for (const cand of withClips) {
        const all = (cand.scenes || []).flatMap(s => s.clips || []);
        const done = all.filter(c => c.has_video).length;
        const card = makeCard(`${cand.id} — ${cand.title} (sceny: ${done}/${all.length})`);
        for (const scene of (cand.scenes || [])) {
          const clips = scene.clips || [];
          if (!clips.length) continue;
          const clip = clips[0];
          const row = document.createElement('div');
          row.className = 'field';
          const video = clip.has_video
            ? `<video controls preload="none" style="display:block;margin:4px 0;max-width:200px;border-radius:6px;"
                  src="${Api.wanAudioClipUrl(currentEpisodeId, cand.id, clip.id)}"></video>`
            : '<em>brak klipu — uruchom W6</em>';
          row.innerHTML = `
            <label>${escapeHtml(scene.id)} [${escapeHtml(scene.scene_intent || '?')}]
              <span class="tag">${escapeHtml(String(clip.duration_s))}s</span>
              <span class="tag">${escapeHtml(clip.camera || '?')}</span></label>
            ${video}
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
        toast('W6 zakończone — klipy gotowe.', 'ok');
        renderList();
      } else {
        toastError(new Error(job.error || 'W6 zakończone błędem — sprawdź log.'));
      }
    }

    async function attachToRunningW6() {
      if (!currentEpisodeId) return;
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('W6', currentEpisodeId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); statusSpan.innerHTML = ''; return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    }

    async function startRun(extra, busyEl) {
      if (!currentEpisodeId) { toast('Wybierz odcinek w pickerze u góry.', 'warn'); return; }
      const el = busyEl || runButton;
      setBusy(el, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const job = await Api.wanAudioRunW6(currentEpisodeId, runParams(extra));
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

    async function startW5Run() {
      if (!currentEpisodeId) { toast('Wybierz odcinek w pickerze u góry.', 'warn'); return; }
      setBusy(w5Button, true, 'W toku…');
      w5StatusSpan.innerHTML = statusTag('running');
      try {
        const job = await Api.wanAudioRunW5(currentEpisodeId, {
          candidate_id: candidateSelect.value || undefined,
        });
        const finished = job.status !== 'running'
          ? job
          : await pollJobUntilDone(job.job_id, (j) => {
              w5StatusSpan.innerHTML = statusTag(j.status);
              updateLogBox(promptLog, j);
            });
        if (finished.status === 'done') {
          toast('W5 zakończone — opisy scen gotowe.', 'ok');
          renderList();
        } else {
          toastError(new Error(finished.error || 'W5 zakończone błędem — sprawdź log.'));
        }
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(w5Button, false);
      }
    }

    async function loadSavedResolution() {
      if (!currentEpisodeId) return;
      try {
        const saved = await Api.wanAudioVideoResolutionGet(currentEpisodeId);
        const resSelect = document.getElementById('w6-resolution');
        if (saved.width && saved.height) {
          const match = RESOLUTION_PRESETS.find(
            (p) => p[2] === saved.width && p[3] === saved.height);
          resSelect.value = match ? match[0] : 'native';
        } else {
          resSelect.value = 'native';
        }
      } catch (_) {  }
    }

    document.getElementById('w6-res-save').addEventListener('click', async () => {
      if (!currentEpisodeId) { toast('Wybierz odcinek w pickerze u góry.', 'warn'); return; }
      const resKey = document.getElementById('w6-resolution').value;
      const preset = RESOLUTION_PRESETS.find((p) => p[0] === resKey);
      const statusEl = document.getElementById('w6-res-status');
      try {
        if (resKey === 'native' || !preset) {
          await Api.wanAudioVideoResolutionSet(currentEpisodeId, null, null);
        } else {
          await Api.wanAudioVideoResolutionSet(currentEpisodeId, preset[2], preset[3]);
        }
        statusEl.textContent = '✓ zapisano';
        setTimeout(() => { statusEl.textContent = ''; }, 3000);
      } catch (err) {
        toastError(err);
      }
    });

    refreshCandidateSelect();
    renderList();
    attachToRunningW6();
    loadSavedResolution();

    document.getElementById('w6-refresh').addEventListener('click', async () => {
      await refreshCandidateSelect();
      await renderList();
    });

    runButton.addEventListener('click', () => startRun({}));
    w5Button.addEventListener('click', () => startW5Run());
  }

  registerPanel('w6', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();
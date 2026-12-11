(function () {
  const container = document.getElementById('panel-w4');

  let currentEpisodeId = null;

  function render() {
    container.innerHTML = '';
    buildClearCard(container, 'R4', () => currentEpisodeId, { idPrefix: 'clr-r4' });

    const voiceCard = makeCard('Głos narracji (klon, per odcinek)');
    voiceCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Wybierz próbkę do sklonowania (katalog wspólny z resztą '
        + 'pipeline\u2019u; wgrywanie próbek: karta F3n trybu narracji). '
        + '"z configu" = fallback na reels_tts.voice z pipeline_config.yaml.',
    }));
    const voiceRow = document.createElement('div');
    voiceRow.className = 'btn-row';
    voiceRow.innerHTML = `
      <select id="r4-voice"><option value="">— z configu (reels_tts.voice) —</option></select>
      <button class="btn btn--primary" id="r4-voice-save">Zapisz głos</button>
      <span id="r4-voice-current" class="field-hint"></span>`;
    voiceCard.appendChild(voiceRow);
    container.appendChild(voiceCard);

    const pickCard = makeCard('Zakres biegu');
    pickCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Odcinek wybierasz w pickerze u góry. Głos i tony: config, sekcja '
        + 'reels_tts (voice.wav = Twój klon głosu EN). Domyślnie: sceny bez audio '
        + 'wszystkich zatwierdzonych kandydatów.',
    }));
    const pickRow = document.createElement('div');
    pickRow.className = 'btn-row';
    pickRow.innerHTML = `
      <select id="r4-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <button class="btn btn--primary" id="r4-run">Run R4</button>
      <button class="btn btn--icon" id="r4-refresh" title="Odśwież">⟳</button>
      <span id="r4-run-status"></span>`;
    pickCard.appendChild(pickRow);
    const log = makeLogBox('r4-log');
    pickCard.appendChild(log);
    container.appendChild(pickCard);

    const listHeader = makeCard('Narracje scen');
    listHeader.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Odsłuchaj każdą scenę; duration decyduje o długości sceny w wideo. '
        + '"Regeneruj" syntetyzuje na nowo tylko tę scenę.',
    }));
    container.appendChild(listHeader);
    const list = document.createElement('div');
    list.id = 'r4-list';
    container.appendChild(list);

    const candidateSelect = document.getElementById('r4-candidate');
    const runButton = document.getElementById('r4-run');
    const statusSpan = document.getElementById('r4-run-status');
    const voiceSelect = document.getElementById('r4-voice');
    const voiceCurrent = document.getElementById('r4-voice-current');

    async function refreshVoiceSelect() {
      voiceSelect.innerHTML = '<option value="">— z configu (reels_tts.voice) —</option>';
      if (!currentEpisodeId) return;
      let voices = [];
      let saved = { wav: '' };
      try {
        [voices, saved] = await Promise.all([
          Api.voices(),
          Api.wanAudioTtsVoiceGet(currentEpisodeId),
        ]);
      } catch (err) { toastError(err); return; }
      for (const v of voices) {
        const opt = document.createElement('option');
        opt.value = `src/voices/${v.filename}`;
        opt.textContent = v.filename;
        voiceSelect.appendChild(opt);
      }
      const savedWav = saved.wav || '';
      const savedBase = savedWav.split(/[\\/]/).pop();
      const match = [...voiceSelect.options].find(
        (o) => o.value === savedWav || (savedBase && o.value.endsWith(`/${savedBase}`)));
      if (match) voiceSelect.value = match.value;
      voiceCurrent.textContent = savedWav
        ? `zapisany: ${savedBase}`
        : 'zapisany: brak (config)';
    }

    document.getElementById('r4-voice-save').addEventListener('click', async (e) => {
      if (!currentEpisodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
      const button = e.target;
      setBusy(button, true, 'Zapisuję…');
      try {
        const res = await Api.wanAudioTtsVoiceSet(currentEpisodeId, voiceSelect.value);
        const base = (res.wav || '').split(/[\\/]/).pop();
        voiceCurrent.textContent = res.wav ? `zapisany: ${base}` : 'zapisany: brak (config)';
        toast(res.wav
          ? `Głos odcinka: ${base} — obowiązuje przy następnym R4.`
          : 'Usunięto nadpisanie — R4 użyje głosu z configu.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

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
        list.innerHTML = '<div class="panel-empty">Wybierz odcinek Rolki w pickerze u góry.</div>';
        return;
      }
      let data;
      try {
        data = await Api.wanAudioCandidates(currentEpisodeId);
      } catch (err) {
        list.innerHTML = `<div class="panel-empty">${escapeHtml(err.message)}</div>`;
        return;
      }
      const withAudio = (data.candidates || []).filter(c =>
        (c.scenes || []).some(s => s.has_audio));
      if (!withAudio.length) {
        list.innerHTML = '<div class="panel-empty">Brak narracji — uruchom R4.</div>';
        return;
      }
      for (const cand of withAudio) {
        const total = (cand.scenes || [])
          .reduce((acc, s) => acc + (s.duration_s || 0), 0);
        const card = makeCard(
          `${cand.id} — ${cand.title} (narracja: ${total.toFixed(1)}s)`);
        for (const scene of (cand.scenes || [])) {
          const row = document.createElement('div');
          row.className = 'field';
          const dur = scene.duration_s != null ? `${scene.duration_s}s` : '—';
          const audioHtml = scene.has_audio
            ? `<audio controls preload="none" style="display:block;margin:4px 0;max-width:340px;"
                 src="${Api.wanAudioAudioUrl(currentEpisodeId, cand.id, scene.id)}"></audio>`
            : '<em>brak audio</em>';
          row.innerHTML = `
            <label>${escapeHtml(scene.id)} [${escapeHtml(scene.scene_intent)}]
              <span class="tag">${escapeHtml(scene.tts_tone || '?')}</span>
              <span class="tag">${escapeHtml(dur)}</span></label>
            <div class="field-hint">${escapeHtml(scene.narration_text_en || '')}</div>
            ${audioHtml}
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
        toast('R4 zakończone — narracje gotowe.', 'ok');
        renderList();
      } else {
        toastError(new Error(job.error || 'R4 zakończone błędem — sprawdź log.'));
      }
    }

    async function attachToRunningR4() {
      if (!currentEpisodeId) return;
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('R4', currentEpisodeId, (j) => {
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
        const job = await Api.wanAudioRunW4(currentEpisodeId, params);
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

    refreshVoiceSelect();
    refreshCandidateSelect();
    renderList();
    attachToRunningR4();

    document.getElementById('r4-refresh').addEventListener('click', async () => {
      await refreshVoiceSelect();
      await refreshCandidateSelect();
      await renderList();
    });

    runButton.addEventListener('click', () =>
      startRun(candidateSelect.value ? { candidate_id: candidateSelect.value } : {}));
  }

  registerPanel('w4', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();

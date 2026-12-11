(function () {
  const container = document.getElementById('panel-f7');
  let currentPodcastId = null;

  function mergeSettings(base, override) {
    return { ...base, ...((override && override.assembly) || {}) };
  }

  async function render(podcastId) {
    currentPodcastId = podcastId;
    container.innerHTML = '';

    if (!podcastId) {
      container.innerHTML = '<div class="panel-empty">Wybierz odcinek w górnym pasku.</div>';
      return;
    }

    let baseSettings, override;
    try {
      [baseSettings, override] = await Promise.all([
        Api.assemblySettings(),
        Api.configGet(podcastId),
      ]);
    } catch (err) {
      toastError(err);
      return;
    }

    const settings = mergeSettings(baseSettings, override);

    const genCard = makeCard(`Parametry montażu — odcinek ${podcastId}`);
    const finalRes = Array.isArray(settings.final_resolution) ? settings.final_resolution : [settings.final_resolution, ''];
    const genGrid = renderFieldGrid([
      { key: 'final_resolution_w', label: 'final_resolution — szerokość', type: 'number', value: finalRes[0] },
      { key: 'final_resolution_h', label: 'final_resolution — wysokość', type: 'number', value: finalRes[1] },
      { key: 'upscale_factor', label: 'upscale_factor', type: 'number', value: settings.upscale_factor },
      { key: 'crossfade_s', label: 'crossfade_s', type: 'number', value: settings.crossfade_s, step: '0.05' },
      { key: 'fps_interpolation', label: 'fps_interpolation', type: 'checkbox', value: settings.fps_interpolation },
      { key: 'upscale_device', label: 'upscale_device', type: 'text', value: settings.upscale_device },
      { key: 'face_restore', label: 'face_restore (domyślne dla tego odcinka)', type: 'checkbox', value: settings.face_restore },
      { key: 'face_restore_device', label: 'face_restore_device', type: 'text', value: settings.face_restore_device },
      { key: 'face_restore_only_center', label: 'face_restore_only_center', type: 'checkbox', value: settings.face_restore_only_center },
      { key: 'video_backend', label: 'video_backend — backend wideo', type: 'select', value: settings.video_backend,
        options: [
          { value: 'wan', label: 'wan (klipy WAN 2.2 i2v — ruch kamery+scena)' },
          { value: 'static', label: 'static (nieruchomy keyframe, zero ruchu)' },
        ],
        hint: 'wan: pełny pipeline F4/F5/F6, najwolniejszy, ruch kamery+scena. static: F4/F5/F6 całkowicie pomijane, F7 montuje nieruchomy obraz.' },
      { key: 'static_keyframe_source', label: 'static_keyframe_source — który keyframe (gdy video_backend=static)', type: 'select', value: settings.static_keyframe_source, options: [{ value: 'studio', label: 'studio (oboje w kadrze, jeden obraz)' }, { value: 'per_speaker', label: 'per_speaker (char_a/char_b wg mówcy)' }] },
    ]);
    genCard.appendChild(genGrid);

    const saveRow = document.createElement('div');
    saveRow.className = 'btn-row';
    saveRow.innerHTML = `<button class="btn btn--primary" id="f7-save">Zapisz dla tego odcinka</button>`;
    genCard.appendChild(saveRow);
    container.appendChild(genCard);

    document.getElementById('f7-save').addEventListener('click', async (e) => {
      const button = e.target;
      const values = readFieldGrid(genGrid);
      const payload = {
        final_resolution: [values.final_resolution_w, values.final_resolution_h],
        upscale_factor: values.upscale_factor,
        crossfade_s: values.crossfade_s,
        fps_interpolation: values.fps_interpolation,
        upscale_device: values.upscale_device,
        face_restore: values.face_restore,
        face_restore_device: values.face_restore_device,
        face_restore_only_center: values.face_restore_only_center,
        video_backend: values.video_backend,
        static_keyframe_source: values.static_keyframe_source,
      };
      setBusy(button, true, 'Zapisuję…');
      try {
        const fullOverride = { ...override, assembly: { ...(override.assembly || {}), ...payload } };
        await Api.configSet(podcastId, fullOverride);
        toast('Zapisano parametry F7 dla tego odcinka.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    const runCard = makeCard('Uruchom F7');
    const faceRow = document.createElement('div');
    faceRow.className = 'field';
    faceRow.style.maxWidth = '320px';
    faceRow.style.marginBottom = '10px';
    faceRow.innerHTML = `
      <label for="f7-face-override">face_restore — TYLKO na ten przebieg</label>
      <select id="f7-face-override">
        <option value="">— użyj ustawienia z karty wyżej —</option>
        <option value="true">wymuś włączone</option>
        <option value="false">wymuś wyłączone</option>
      </select>
      <span class="field-hint">Nie zmienia trwałego ustawienia odcinka, tylko ten jeden przebieg (przydatne do A/B).</span>
    `;
    runCard.appendChild(faceRow);

    const videoBackendRow = document.createElement('div');
    videoBackendRow.className = 'field';
    videoBackendRow.style.maxWidth = '320px';
    videoBackendRow.style.marginBottom = '10px';
    videoBackendRow.innerHTML = `
      <label for="f7-video-backend-override">video_backend — TYLKO na ten przebieg</label>
      <select id="f7-video-backend-override">
        <option value="">— użyj ustawienia z karty wyżej —</option>
        <option value="wan">wan (klipy WAN)</option>
        <option value="static">static (nieruchomy keyframe)</option>
      </select>
      <label for="f7-static-source-override" style="margin-top:8px;">static_keyframe_source — na ten przebieg (gdy video_backend=static)</label>
      <select id="f7-static-source-override">
        <option value="">— użyj ustawienia z karty wyżej —</option>
        <option value="studio">studio (oboje w kadrze)</option>
        <option value="per_speaker">per_speaker (char_a/char_b)</option>
      </select>
      <span class="field-hint">Nie zmienia trwałego ustawienia odcinka, tylko ten jeden przebieg (przydatne do A/B między backendami).</span>
    `;
    runCard.appendChild(videoBackendRow);

    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f7-run">Run F7</button>
      <span id="f7-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f7-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f7-run');
    const statusSpan = document.getElementById('f7-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') toast('F7 zakończone — odcinek gotowy.', 'ok');
      else toastError(new Error(job.error || 'F7 zakończone błędem — sprawdź log subprocesu.'));
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F7', currentPodcastId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    })();

    runButton.addEventListener('click', async (e) => {
      const button = e.target;
      const overrideVal = document.getElementById('f7-face-override').value;
      const videoBackendVal = document.getElementById('f7-video-backend-override').value;
      const staticSrcVal = document.getElementById('f7-static-source-override').value;
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const extra = overrideVal === '' ? {} : { face_restore: overrideVal === 'true' };
        if (videoBackendVal !== '') extra.video_backend = videoBackendVal;
        if (staticSrcVal !== '') extra.static_keyframe_source = staticSrcVal;
        const job = await runPhaseAndPoll('F7', currentPodcastId, extra, (j) => {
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

  registerPanel('f7', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();
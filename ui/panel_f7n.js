(function () {
  const container = document.getElementById('panel-f7n');
  let currentPodcastId = null;

  function mergeNarrationSettings(base, override) {
    return { ...base, ...((override && override.narration) || {}) };
  }

  async function render(podcastId) {
    currentPodcastId = podcastId;
    container.innerHTML = '';

    const infoCard = makeCard('F7n — Montaż finalny');
    infoCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Sklejka klipów -> upscale -> mux z audio narratora -> plik finalny ({podcast_id}_rolka.mp4). face_restore jest WYMUSZONE wyłączone (sceny bez gadających głów nie mają z tego korzyści). Crossfade między scenami wyłączony na start (twarde cięcia).',
    }));
    container.appendChild(infoCard);

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku.',
      }));
      return;
    }

    let baseNarrationSettings, override;
    try {
      [baseNarrationSettings, override] = await Promise.all([
        Api.narrationSettings(),
        Api.configGet(podcastId),
      ]);
    } catch (err) {
      toastError(err);
      return;
    }

    const settings = mergeNarrationSettings(baseNarrationSettings, override);

    const genCard = makeCard(`Ustawienia ogólne narracji — odcinek ${podcastId}`);
    const finalRes = Array.isArray(settings.final_resolution) ? settings.final_resolution : [1080, 1920];
    const genGrid = renderFieldGrid([
      { key: 'final_resolution_w', label: 'final_resolution — szerokość', type: 'number', value: finalRes[0] },
      { key: 'final_resolution_h', label: 'final_resolution — wysokość', type: 'number', value: finalRes[1],
        hint: 'Domyślnie 1080x1920 (9:16, pod Reels/Shorts/FB). Zmień na 1280x720 dla 16:9.' },
      { key: 'target_word_count_min', label: 'Cel długości narracji — min słów (F1n)', type: 'number',
        value: settings.target_word_count_min },
      { key: 'target_word_count_max', label: 'Cel długości narracji — max słów (F1n)', type: 'number',
        value: settings.target_word_count_max,
        hint: 'Wartość początkowa wyliczona z tempa mowy PL (~140 wpm). Orientacyjny cel, nie sztywny wymóg — kalibruj empirycznie po porównaniu z rzeczywistym duration_s z F3n.' },
    ]);
    genCard.appendChild(genGrid);

    const saveRow = document.createElement('div');
    saveRow.className = 'btn-row';
    saveRow.innerHTML = `<button class="btn btn--primary" id="f7n-save">Zapisz dla tego odcinka</button>`;
    genCard.appendChild(saveRow);
    container.appendChild(genCard);

    document.getElementById('f7n-save').addEventListener('click', async (e) => {
      const button = e.target;
      const values = readFieldGrid(genGrid);
      const payload = {
        final_resolution: [values.final_resolution_w, values.final_resolution_h],
        target_word_count_min: values.target_word_count_min,
        target_word_count_max: values.target_word_count_max,
      };
      setBusy(button, true, 'Zapisuję…');
      try {
        const fullOverride = { ...override, narration: { ...(override.narration || {}), ...payload } };
        await Api.configSet(podcastId, fullOverride);
        toast('Zapisano ustawienia narracji dla tego odcinka.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    const runCard = makeCard('Uruchom F7n');

    const testRow = document.createElement('div');
    testRow.className = 'field';
    testRow.style.maxWidth = '320px';
    testRow.style.marginBottom = '10px';
    testRow.innerHTML = `
      <label for="f7n-max-scenes">Test: zmontuj tylko sceny do (scene_index)</label>
      <input type="number" id="f7n-max-scenes" placeholder="puste = wszystkie sceny">
      <span class="field-hint">Przydatne do szybkiego podglądu początku odcinka bez czekania na cały montaż.</span>
    `;
    runCard.appendChild(testRow);

    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f7n-run">Run F7n</button>
      <span id="f7n-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f7n-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f7n-run');
    const statusSpan = document.getElementById('f7n-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') toast('F7n zakończone — rolka gotowa.', 'ok');
      else toastError(new Error(job.error || 'F7n zakończone błędem — sprawdź log subprocesu.'));
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F7n', currentPodcastId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    })();

    runButton.addEventListener('click', async (e) => {
      const button = e.target;
      const maxScenesVal = document.getElementById('f7n-max-scenes').value;
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const extra = {};
        if (maxScenesVal !== '') extra.max_scenes = Number(maxScenesVal);
        const job = await runPhaseAndPoll('F7n', currentPodcastId, extra, (j) => {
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

  registerPanel('f7n', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();

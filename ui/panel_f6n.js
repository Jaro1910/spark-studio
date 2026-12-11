(function () {
  const container = document.getElementById('panel-f6n');
  let currentPodcastId = null;

  function mergeVideoGenSettings(base, override) {
    return { ...base, ...((override && override.video_gen) || {}) };
  }

  async function render(podcastId) {
    currentPodcastId = podcastId;
    container.innerHTML = '';

    const infoCard = makeCard('F6n — Wideo (WAN 2.2 i2v)');
    infoCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Generuje klip per pod-fragment ~5s. KAŻDY pod-fragment ma WŁASNY, niezależny keyframe (z F2n_kf) i jest generowany NIEZALEŻNIE — bez chainingu klatek między pod-fragmentami (naprawa po obserwacji: chaining last_frame→init_image powodował kumulującą się degradację/przesycenie kolorów po 2+ fragmentach). Parametry jakości są WSPÓLNE z F6 dialogowym (video_gen.*) — zmiana tutaj wpływa na oba tryby.',
    }));
    container.appendChild(infoCard);

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku.',
      }));
      return;
    }

    let baseSettings, backends, override;
    try {
      [baseSettings, backends, override] = await Promise.all([
        Api.videoGenSettings(),
        Api.attentionBackends(),
        Api.configGet(podcastId),
      ]);
    } catch (err) {
      toastError(err);
      return;
    }

    const settings = mergeVideoGenSettings(baseSettings, override);

    const genCard = makeCard(`Parametry jakości WAN — odcinek ${podcastId}`);
    const genGrid = renderFieldGrid([
      { key: 'width', label: 'width', type: 'number', value: settings.width },
      { key: 'height', label: 'height', type: 'number', value: settings.height },
      { key: 'fps', label: 'fps', type: 'number', value: settings.fps },
      { key: 'steps', label: 'steps', type: 'number', value: settings.steps },
      { key: 'guidance', label: 'guidance', type: 'number', value: settings.guidance, step: '0.1' },
      { key: 'flow_shift', label: 'flow_shift', type: 'number', value: settings.flow_shift, step: '0.1' },
      { key: 'boundary_ratio', label: 'boundary_ratio', type: 'number', value: settings.boundary_ratio, step: '0.01' },
      { key: 'lean_blocks', label: 'lean_blocks', type: 'checkbox', value: settings.lean_blocks },
      { key: 'attention_backend', label: 'attention_backend', type: 'select', value: settings.attention_backend, options: backends },
      { key: 'cache_threshold', label: 'cache_threshold', type: 'number', value: settings.cache_threshold, step: '0.01',
        hint: '0 = wyłączony FirstBlockCache. ~1.6x speedup bez widocznej utraty jakości przy wyższych wartościach.' },
      { key: 'seed', label: 'seed', type: 'number', value: settings.seed },
      { key: 'negative_prompt', label: 'negative_prompt', type: 'textarea', value: settings.negative_prompt },
    ]);
    genCard.appendChild(genGrid);

    const saveRow = document.createElement('div');
    saveRow.className = 'btn-row';
    saveRow.innerHTML = `<button class="btn btn--primary" id="f6n-save">Zapisz dla tego odcinka</button>`;
    genCard.appendChild(saveRow);
    container.appendChild(genCard);

    document.getElementById('f6n-save').addEventListener('click', async (e) => {
      const button = e.target;
      const values = readFieldGrid(genGrid);
      setBusy(button, true, 'Zapisuję…');
      try {
        const fullOverride = { ...override, video_gen: { ...(override.video_gen || {}), ...values } };
        await Api.configSet(podcastId, fullOverride);
        toast('Zapisano parametry F6n (WAN) dla tego odcinka.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    const runCard = makeCard('Uruchom F6n');

    const resumeRow = document.createElement('div');
    resumeRow.className = 'checkbox-row';
    resumeRow.style.marginBottom = '10px';
    resumeRow.innerHTML = `
      <input type="checkbox" id="f6n-resume">
      <label for="f6n-resume">resume — pomiń już wygenerowane klipy</label>
    `;
    runCard.appendChild(resumeRow);
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint', style: 'margin-bottom:10px;',
      textContent: 'Jeśli usunąłeś ręcznie clip+embedding dla fragmentu (po zmianie motion_prompt), resume sam dogeneruje brakujący embedding przez F5n i wygeneruje wideo.',
    }));

    const testRow = document.createElement('div');
    testRow.className = 'field';
    testRow.style.maxWidth = '320px';
    testRow.style.marginBottom = '10px';
    testRow.innerHTML = `
      <label for="f6n-only-scene">Test: tylko jedna scena (scene_index)</label>
      <input type="number" id="f6n-only-scene" placeholder="puste = wszystkie sceny">
      <span class="field-hint">Przydatne do szybkiego sprawdzenia jakości motion_prompt zanim odpalisz cały odcinek.</span>
    `;
    runCard.appendChild(testRow);

    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f6n-run">Run F6n</button>
      <span id="f6n-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f6n-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f6n-run');
    const statusSpan = document.getElementById('f6n-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') toast('F6n zakończone.', 'ok');
      else toastError(new Error(job.error || 'F6n zakończone błędem — sprawdź log subprocesu.'));
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F6n', currentPodcastId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    })();

    runButton.addEventListener('click', async (e) => {
      const button = e.target;
      const resume = document.getElementById('f6n-resume').checked;
      const onlySceneVal = document.getElementById('f6n-only-scene').value;
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const extra = {};
        if (resume) extra.resume = true;
        if (onlySceneVal !== '') extra.only_scene = Number(onlySceneVal);
        const job = await runPhaseAndPoll('F6n', currentPodcastId, extra, (j) => {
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

  registerPanel('f6n', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();

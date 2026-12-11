(function () {
  const container = document.getElementById('panel-f1');
  let currentPodcastId = null;

  function mergeLlmSettings(base, override) {
    const llmOverride = (override && override.llm) || {};
    return {
      model: llmOverride.model ?? base.model,
      options: { ...base.options, ...(llmOverride.options || {}) },
      stage_temperature: { ...base.stage_temperature, ...(llmOverride.stage_temperature || {}) },
    };
  }

  async function render(podcastId) {
    currentPodcastId = podcastId;
    container.innerHTML = '';

    if (!podcastId) {
      container.innerHTML = '<div class="panel-empty">Wybierz odcinek w górnym pasku.</div>';
      return;
    }

    let baseSettings, override, models, stages, dialogSettings, genderChoices;
    try {
      [baseSettings, override, models, stages, dialogSettings, genderChoices] = await Promise.all([
        Api.llmSettings(),
        Api.configGet(podcastId),
        Api.llmModels(),
        Api.llmStages(),
        Api.dialogSettings(),
        Api.dialogGenders(),
      ]);
    } catch (err) {
      toastError(err);
      return;
    }

    const settings = mergeLlmSettings(baseSettings, override);

    const dialogOverride = (override && override.dialog) || {};
    const genderValues = {
      gender_a: dialogOverride.gender_a ?? dialogSettings.gender_a ?? 'female',
      gender_b: dialogOverride.gender_b ?? dialogSettings.gender_b ?? 'male',
    };
    const genderOptions = (genderChoices && genderChoices.length) ? genderChoices : ['female', 'male'];

    const modelCard = makeCard(`Model i opcje inferencji — odcinek ${podcastId}`);
    const modelOptions = models.length ? models : [settings.model];
    if (!models.length) {
      const warn = document.createElement('div');
      warn.className = 'field-hint';
      warn.style.marginBottom = '8px';
      warn.textContent = 'Ollama nie odpowiada — pokazuję tylko aktualnie skonfigurowany model.';
      modelCard.appendChild(warn);
    }

    const modelGrid = renderFieldGrid([
      { key: 'model', label: 'Model', type: 'select', value: settings.model, options: modelOptions },
      { key: 'temperature', label: 'Temperature (fallback)', type: 'number', value: settings.options.temperature, step: '0.05',
        hint: 'Używana, gdy podetap nie ma własnej wartości poniżej.' },
      { key: 'num_ctx', label: 'num_ctx', type: 'number', value: settings.options.num_ctx },
      { key: 'num_predict', label: 'num_predict', type: 'number', value: settings.options.num_predict,
        hint: '-1 = bez limitu' },
      { key: 'top_p', label: 'top_p', type: 'number', value: settings.options.top_p, step: '0.05' },
      { key: 'top_k', label: 'top_k', type: 'number', value: settings.options.top_k },
    ]);
    modelCard.appendChild(modelGrid);

    const stageCard = makeCard('Temperatury per-podetap (llm.stage_temperature)');
    const stageHint = document.createElement('div');
    stageHint.className = 'field-hint';
    stageHint.style.marginBottom = '8px';
    stageHint.textContent = 'f4_motion dotyczy fazy F4 (Motion), ale to ta sama sekcja configu — zmiana tutaj wpływa też na F4.';
    stageCard.appendChild(stageHint);

    const stageFields = stages.map(key => ({
      key: `stage_${key}`,
      label: key,
      type: 'number',
      value: settings.stage_temperature[key],
      step: '0.05',
    }));
    const stageGrid = renderFieldGrid(stageFields);
    stageCard.appendChild(stageGrid);

    const genderCard = makeCard('Płeć mówców (rodzaj gramatyczny dialogu)');
    const genderHint = document.createElement('div');
    genderHint.className = 'field-hint';
    genderHint.style.marginBottom = '8px';
    genderHint.textContent = 'Wpływa wyłącznie na rodzaj gramatyczny wypowiedzi w tekście ("byłem" vs "byłam"). Nie zmienia wyglądu postaci (F2) ani głosu (F3). Działa przy następnym Run F1.';
    genderCard.appendChild(genderHint);

    const genderLabelFor = (g) => (g === 'female' ? 'kobieta' : g === 'male' ? 'mężczyzna' : g);
    const genderSelectOptions = genderOptions.map(g => ({ value: g, label: genderLabelFor(g) }));
    const genderGrid = renderFieldGrid([
      { key: 'gender_a', label: 'Mówca A (reporter/questioner)', type: 'select',
        value: genderValues.gender_a, options: genderSelectOptions },
      { key: 'gender_b', label: 'Mówca B (ekspert/responder)', type: 'select',
        value: genderValues.gender_b, options: genderSelectOptions },
    ]);
    genderCard.appendChild(genderGrid);

    container.appendChild(modelCard);
    container.appendChild(stageCard);
    container.appendChild(genderCard);

    const saveRow = document.createElement('div');
    saveRow.className = 'btn-row';
    saveRow.innerHTML = `
      <button class="btn btn--primary" id="f1-save">Zapisz dla tego odcinka</button>
      <span class="field-hint">Zapisuje do config_override.yaml TEGO odcinka — inne odcinki nie są dotknięte.</span>
    `;
    stageCard.appendChild(saveRow);

    document.getElementById('f1-save').addEventListener('click', async (e) => {
      const button = e.target;
      const modelValues = readFieldGrid(modelGrid);
      const stageValues = readFieldGrid(stageGrid);
      const stageTemperature = {};
      for (const key of stages) stageTemperature[key] = stageValues[`stage_${key}`];

      const payload = {
        llm: {
          model: modelValues.model,
          options: {
            temperature: modelValues.temperature,
            num_ctx: modelValues.num_ctx,
            num_predict: modelValues.num_predict,
            top_p: modelValues.top_p,
            top_k: modelValues.top_k,
          },
          stage_temperature: stageTemperature,
        },
        dialog: readFieldGrid(genderGrid),
      };

      setBusy(button, true, 'Zapisuję…');
      try {
        const fullOverride = { ...override, ...payload };
        await Api.configSet(podcastId, fullOverride);
        toast('Zapisano ustawienia LLM dla tego odcinka.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    const runCard = makeCard('Uruchom F1');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f1-run">Run F1</button>
      <span id="f1-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f1-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f1-run');
    const statusSpan = document.getElementById('f1-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') toast('F1 zakończone.', 'ok');
      else toastError(new Error(job.error || 'F1 zakończone błędem — sprawdź log subprocesu.'));
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F1', currentPodcastId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    })();

    runButton.addEventListener('click', async (e) => {
      const button = e.target;
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const job = await runPhaseAndPoll('F1', currentPodcastId, {}, (j) => {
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

  registerPanel('f1', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();
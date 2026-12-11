(function () {
  const container = document.getElementById('panel-f3n');

  async function render(podcastId) {
    container.innerHTML = '';

    let voices, toneChoices;
    try {
      [voices, toneChoices] = await Promise.all([
        Api.voices(),
        Api.narrationToneChoices(),
      ]);
    } catch (err) {
      toastError(err);
      return;
    }

    const infoCard = makeCard('F3n — TTS (narrator, 1 głos)');
    infoCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Jeden mówca dla całej narracji. Ton jest GLOBALNY (wybierany tutaj), nie automatyczny per-zdanie jak w dialogu — narracja ma spokojny, jednolity charakter.',
    }));
    container.appendChild(infoCard);

    const voicesCard = makeCard('Próbki głosu do klonowania (globalne, src/voices/)');
    const voicesHint = document.createElement('div');
    voicesHint.className = 'field-hint';
    voicesHint.style.marginBottom = '8px';
    voicesHint.textContent = 'Współdzielone między WSZYSTKIMI odcinkami i OBOMA trybami (dialog/narracja) — to nie jest ustawienie per-podcast.';
    voicesCard.appendChild(voicesHint);

    const voicesList = document.createElement('div');
    voicesList.className = 'file-list';
    function renderVoicesList() {
      voicesList.innerHTML = voices.length ? voices.map(v => `
        <div class="file-row">
          <span class="file-row__name">${escapeHtml(v.filename)}</span>
          <span class="file-row__meta">${formatBytes(v.size_bytes)}
            <button class="btn btn--icon" data-delete-voice="${escapeHtml(v.filename)}" title="Usuń">✕</button>
          </span>
        </div>
      `).join('') : '<div class="field-hint">Brak próbek — wgraj plik poniżej.</div>';
    }
    renderVoicesList();
    voicesCard.appendChild(voicesList);

    const uploadRow = document.createElement('div');
    uploadRow.className = 'btn-row';
    uploadRow.innerHTML = `
      <input type="file" id="f3n-voice-file" accept=".wav,.mp3,.flac,.m4a">
      <button class="btn btn--primary" id="f3n-voice-upload">Wgraj próbkę</button>
    `;
    voicesCard.appendChild(uploadRow);
    container.appendChild(voicesCard);

    voicesList.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-delete-voice]');
      if (!btn) return;
      const filename = btn.dataset.deleteVoice;
      if (!confirm(`Usunąć próbkę "${filename}"? Jeśli jest używana jako narration.voice.wav jakiegoś odcinka, ten odcinek przestanie działać przy następnym F3n.`)) return;
      try {
        await Api.deleteVoice(filename);
        voices = voices.filter(v => v.filename !== filename);
        renderVoicesList();
        toast(`Usunięto ${filename}.`, 'ok');
      } catch (err) {
        toastError(err);
      }
    });

    document.getElementById('f3n-voice-upload').addEventListener('click', async (e) => {
      const button = e.target;
      const fileInput = document.getElementById('f3n-voice-file');
      const file = fileInput.files[0];
      if (!file) { toast('Wybierz plik audio.', 'error'); return; }
      const formData = new FormData();
      formData.append('file', file);
      setBusy(button, true, 'Wgrywam…');
      try {
        const sample = await Api.uploadVoice(formData);
        voices.push(sample);
        renderVoicesList();
        fileInput.value = '';
        toast(`Wgrano ${sample.filename}.`, 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku, aby ustawić głos narratora.',
      }));
      return;
    }

    let settings, override;
    try {
      [settings, override] = await Promise.all([
        Api.narrationSettings(),
        Api.configGet(podcastId),
      ]);
    } catch (err) {
      toastError(err);
      return;
    }

    const voiceOverride = (override.narration && override.narration.voice) || settings.voice || {};
    const voiceFileOptions = ['', ...voices.map(v => v.filename)];
    const currentWavFilename = voiceOverride.wav ? voiceOverride.wav.split(/[\\/]/).pop() : '';

    const voiceCard = makeCard(`Głos narratora — odcinek ${podcastId}`);
    const voiceGrid = renderFieldGrid([
      { key: 'name', label: 'Opis głosu (gdy brak klona)', type: 'text',
        value: voiceOverride.name || '', hint: 'Po angielsku, np. „a middle-aged man, deep calm voice”. VoxCPM2 sam tworzy głos z opisu i trzyma go w kolejnych wypowiedziach.' },
      { key: 'wav', label: 'Klon próbki głosu (priorytet nad opisem)', type: 'select',
        value: currentWavFilename, options: voiceFileOptions },
      { key: 'tone', label: 'Ton (globalny, cały odcinek)', type: 'select',
        value: voiceOverride.tone || 'spokojny', options: toneChoices,
        hint: 'Jeden ton dla całej narracji — narracja ma spokojny, jednolity charakter.' },
    ]);
    voiceCard.appendChild(voiceGrid);

    const voiceSaveRow = document.createElement('div');
    voiceSaveRow.className = 'btn-row';
    voiceSaveRow.innerHTML = `<button class="btn btn--primary" id="f3n-voice-save">Zapisz głos narratora</button>`;
    voiceCard.appendChild(voiceSaveRow);
    container.appendChild(voiceCard);

    document.getElementById('f3n-voice-save').addEventListener('click', async (e) => {
      const button = e.target;
      const values = readFieldGrid(voiceGrid);
      const voicePayload = {};
      if (values.name) voicePayload.name = values.name;
      if (values.wav) voicePayload.wav = `src/voices/${values.wav}`;
      if (values.tone) voicePayload.tone = values.tone;
      setBusy(button, true, 'Zapisuję…');
      try {
        const fullOverride = {
          ...override,
          narration: { ...(override.narration || {}), voice: voicePayload },
        };
        await Api.configSet(podcastId, fullOverride);
        override = fullOverride;
        toast('Zapisano głos narratora dla tego odcinka.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    const runCard = makeCard('Uruchom F3n');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f3n-run">Run F3n</button>
      <span id="f3n-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f3n-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f3n-run');
    const statusSpan = document.getElementById('f3n-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') toast('F3n zakończone.', 'ok');
      else toastError(new Error(job.error || 'F3n zakończone błędem — sprawdź log subprocesu.'));
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F3n', podcastId, (j) => {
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
        const job = await runPhaseAndPoll('F3n', podcastId, {}, (j) => {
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

  registerPanel('f3n', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();

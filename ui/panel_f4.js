(function () {
  const container = document.getElementById('panel-f4');

  function render(podcastId) {
    container.innerHTML = '';

    const infoCard = makeCard('Parametry F4');
    infoCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Model i temperatura (llm.stage_temperature.f4_motion) są wspólne z F1 — edytuj w zakładce "F1 · Dialog".',
    }));
    container.appendChild(infoCard);

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku.',
      }));
      return;
    }

    const runCard = makeCard('Uruchom F4');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f4-run">Run F4</button>
      <span id="f4-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f4-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f4-run');
    const statusSpan = document.getElementById('f4-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') toast('F4 zakończone.', 'ok');
      else toastError(new Error(job.error || 'F4 zakończone błędem — sprawdź log subprocesu.'));
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F4', podcastId, (j) => {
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
        const job = await runPhaseAndPoll('F4', podcastId, {}, (j) => {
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

  registerPanel('f4', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();
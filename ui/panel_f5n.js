(function () {
  const container = document.getElementById('panel-f5n');

  function render(podcastId) {
    container.innerHTML = '';

    const infoCard = makeCard('F5n — Embed (umT5-xxl)');
    infoCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Enkoduje motion_prompts każdej sceny (z F4n) przez umT5-xxl — WAN wymaga embeddingów tekstowych niezależnie od trybu. Brak parametrów do edycji — analogicznie do F5 dialogowego.',
    }));
    container.appendChild(infoCard);

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku.',
      }));
      return;
    }

    const runCard = makeCard('Uruchom F5n');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f5n-run">Run F5n</button>
      <span id="f5n-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f5n-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f5n-run');
    const statusSpan = document.getElementById('f5n-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') toast('F5n zakończone.', 'ok');
      else toastError(new Error(job.error || 'F5n zakończone błędem — sprawdź log subprocesu.'));
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F5n', podcastId, (j) => {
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
        const job = await runPhaseAndPoll('F5n', podcastId, {}, (j) => {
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

  registerPanel('f5n', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();

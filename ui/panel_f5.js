(function () {
  const container = document.getElementById('panel-f5');

  async function render(podcastId) {
    container.innerHTML = '';

    if (!podcastId) {
      container.innerHTML = '<div class="panel-empty">Wybierz odcinek w górnym pasku.</div>';
      return;
    }

    const statusCard = makeCard('Status embeddingów');
    try {
      const artifacts = await Api.artifacts(podcastId);
      const count = artifacts.embeds.length;
      statusCard.appendChild(Object.assign(document.createElement('div'), {
        innerHTML: `<span class="tag ${count > 0 ? 'tag--ok' : ''}">${count} embeddingów zapisanych</span>`,
      }));
    } catch (err) {
      toastError(err);
    }
    container.appendChild(statusCard);

    const runCard = makeCard('Uruchom F5');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f5-run">Run F5</button>
      <span id="f5-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f5-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f5-run');
    const statusSpan = document.getElementById('f5-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('F5 zakończone.', 'ok');
        render(podcastId);
      } else {
        toastError(new Error(job.error || 'F5 zakończone błędem — sprawdź log subprocesu.'));
      }
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F5', podcastId, (j) => {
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
        const job = await runPhaseAndPoll('F5', podcastId, {}, (j) => {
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

  registerPanel('f5', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();
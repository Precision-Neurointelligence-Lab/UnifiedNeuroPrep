(() => {
  const byId = id => document.getElementById(id);
  const value = id => byId(id).value.trim();
  const status = byId('wb-status');
  const output = byId('action-output');
  let token = '';
  let ready = false;
  let pendingAgent = null;
  let guide = 'choose';
  let guidedBids = '';
  let activeJob = false;
  let jobTimer = null;
  let latestAiReviewId = '';

  function rememberProject(project) {
    try { localStorage.setItem('unifiedneuroprep.project', project); } catch (_) { /* optional browser storage */ }
  }

  function previousProject() {
    try { return localStorage.getItem('unifiedneuroprep.project'); } catch (_) { return null; }
  }

  function renderJob(job) {
    if (job.status === 'none') return;
    activeJob = job.status === 'running';
    byId('run-btn').disabled = activeJob || !ready;
    const stages = Object.entries(job.stages || {}).map(([name, state]) =>
      `${name}: ${state.status}${state.detail ? ' — ' + state.detail : ''}`);
    const logs = (job.logs || []).map(log => `Log ${log.modality}: ${log.path}\n${log.tail.slice(-1400)}`);
    byId('job-status').textContent = [
      `Processing job ${job.status} · ${job.phase || ''}`,
      `Started ${job.started_at || ''} · Updated ${job.updated_at || ''}`,
      ...stages,
      job.error || '',
      ...(job.result?.errors || []),
      ...(job.result?.archives || []).map(path => `Package: ${path}`),
      ...logs
    ].filter(Boolean).join('\n');
  }

  async function trackJob(project, initial = null) {
    if (jobTimer) clearTimeout(jobTimer);
    try {
      const job = initial || await api('job_status', {project});
      renderJob(job);
      if (job.status === 'running') {
        jobTimer = setTimeout(() => trackJob(project), 5000);
      } else if (job.status === 'completed' || job.status === 'completed_with_errors') {
        const qc = await api('qc', {project});
        output.textContent = `Job ${job.status}. QC evidence: ${qc.file}\n` +
          qc.routes.map(route => `${route.modality}: ${route.attention}; decisions ${JSON.stringify(route.latest_decisions)}`).join('\n');
      }
    } catch (error) {
      byId('job-status').textContent = error.message;
    }
  }

  function openControls() {
    byId('controls').classList.add('open');
    byId('controls-toggle').setAttribute('aria-expanded', 'true');
    byId('controls-toggle').textContent = 'Hide project details and local actions ↑';
  }

  function selectInput(which) {
    switchTab(which);
    guide = which === 'bids' ? 'bids_source' : 'dicom_source';
    message(which === 'bids'
      ? 'Paste the path to your BIDS folder, or an existing project.toml file.'
      : 'Paste the path to your DICOM folder or archive. You can review every proposed BIDS mapping before assembly.');
  }

  async function guidedAnswer(answer) {
    if (guide === 'choose') {
      if (/dicom/i.test(answer)) return selectInput('dicom');
      if (/bids/i.test(answer)) return selectInput('bids');
      message('Choose “I have DICOM” or “I have BIDS” to begin. Open the optional AI provider settings for open-ended questions.');
      return;
    }
    if (guide === 'bids_source') {
      if (answer.endsWith('.toml')) {
        byId('project-path').value = answer;
        openControls();
        if (ready) {
          const plan = await api('plan', {project: answer});
          showPlan(plan);
          message('Project plan ready. Review the status of each modality below before choosing Run.');
        } else message('Project file noted. On your own computer, run ./run.sh web to inspect the plan and process local data.');
        guide = 'done';
      } else {
        guidedBids = answer;
        byId('new-bids').value = answer;
        guide = 'bids_output';
        message('Where should the processed output go? Paste an output folder path outside the BIDS input.');
      }
      return;
    }
    if (guide === 'bids_output') {
      byId('new-output').value = answer;
      const config = answer.replace(/\/$/, '') + '/project.toml';
      byId('new-project').value = config;
      byId('new-name').value = 'MyStudy';
      byId('project-step').open = true;
      openControls();
      if (ready) {
        const result = await api('project', {project: config, name: 'MyStudy', bids: guidedBids,
          output: answer, modalities: ['smri', 'fmri', 'dwi', 'eeg', 'flair']});
        byId('project-path').value = result.project;
        const plan = await api('plan', {project: result.project});
        showPlan(plan);
        message('I created the project file and inspected the inputs. Review the plan below; missing tools or resources appear as blocked with a reason. Change the project details if needed before running.');
      } else message('These paths are ready for local setup. Download the repository and run ./run.sh web to create the project and inspect your data.');
      guide = 'done';
      return;
    }
    const next = {dicom_source: ['dicom-source', 'dicom_work', 'Choose a private work folder for conversion metadata.'],
      dicom_work: ['dicom-work', 'dicom_regex', 'How can a pseudonym subject ID be found in each input path? Enter a regular expression with a named “sub” group, for example sub-(?P<sub>[A-Za-z0-9]+).'],
      dicom_regex: ['dicom-regex', 'dicom_output', 'Where should the new BIDS folder go?'],
      dicom_output: ['dicom-output', 'done', 'The DICOM fields are ready. Open the local actions below to scan, probe and convert, then review the proposed mapping before assembling BIDS.']};
    if (next[guide]) {
      const [field, stage, prompt] = next[guide];
      byId(field).value = answer;
      guide = stage;
      if (stage === 'done') openControls();
      message(prompt);
      return;
    }
    message('Your setup is ready for review below. You can choose another starting point or open optional AI Q&A for questions.');
  }

  function message(text, kind = 'assistant') {
    const bubble = document.createElement('div');
    bubble.className = 'wb-message ' + kind;
    bubble.textContent = text;
    byId('chat-history').append(bubble);
    byId('chat-history').scrollTop = byId('chat-history').scrollHeight;
  }

  function clearAgentProposal() {
    pendingAgent = null;
    byId('agent-proposal').hidden = true;
    byId('agent-proposal-text').textContent = '';
  }

  async function api(action, fields = {}) {
    if (!ready) throw new Error('Run ./run.sh web on your own computer to use local actions.');
    const response = await fetch('/api/action', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-UnifiedNeuroPrep-Token': token},
      body: JSON.stringify({action, ...fields})
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Local action failed');
    return result;
  }

  async function perform(button, task) {
    const old = button.textContent;
    button.disabled = true;
    button.textContent = 'Working…';
    output.textContent = 'Working locally…';
    try {
      const result = await task();
      return result;
    } catch (error) {
      output.textContent = error.message;
      return null;
    } finally {
      button.textContent = old;
      button.disabled = !ready || (button.id === 'run-btn' && activeJob);
    }
  }

  function showPlan(data) {
    const target = byId('plan-results');
    target.replaceChildren();
    const heading = document.createElement('p');
    heading.textContent = data.name + ' · ' + data.sessions + ' session(s)';
    target.append(heading);
    for (const stage of data.stages) {
      const row = document.createElement('div');
      row.className = 'wb-stage';
      const title = document.createElement('b');
      title.textContent = stage.modality + ' · ' + stage.sessions + ' session(s)';
      const state = document.createElement('span');
      state.className = 'wb-state ' + stage.status;
      state.textContent = stage.status;
      const reason = document.createElement('span');
      reason.className = 'reason';
      reason.textContent = stage.reason || 'Ready for processing';
      row.append(title, state, reason);
      target.append(row);
    }
    byId('run-btn').disabled = !ready || activeJob || !data.stages.some(s => s.status === 'ready');
    const review = byId('review-modality');
    const selected = review.value;
    review.replaceChildren();
    data.stages.forEach(stage => {
      const option = document.createElement('option');
      option.value = stage.modality;
      option.textContent = stage.modality;
      review.append(option);
    });
    if ([...review.options].some(option => option.value === selected)) review.value = selected;
  }

  function dicomFields() {
    return {
      source: value('dicom-source'), work: value('dicom-work'),
      id_regex: value('dicom-regex'), out: value('dicom-output'),
      for: value('dicom-for'), zip_is_series: byId('zip-is-series').checked
    };
  }

  function showMapping(rows) {
    const target = byId('mapping-view');
    target.hidden = false;
    target.replaceChildren();
    if (!rows.length) {
      target.textContent = 'No mapping rows yet. Run Classify after Convert.';
      return;
    }
    const table = document.createElement('table');
    const head = document.createElement('tr');
    for (const label of ['Series', 'Description', 'Proposed BIDS', 'Reason', 'Override']) {
      const cell = document.createElement('th');
      cell.textContent = label;
      head.append(cell);
    }
    table.append(head);
    for (const row of rows) {
      const tr = document.createElement('tr');
      for (const text of [
        row.series_id, row.description, [row.datatype, row.suffix].filter(Boolean).join('/'),
        row.reason
      ]) {
        const cell = document.createElement('td');
        cell.textContent = text;
        tr.append(cell);
      }
      const cell = document.createElement('td');
      const input = document.createElement('input');
      input.type = 'text';
      input.value = row.override || '';
      input.placeholder = 'exclude or func/bold:rest';
      input.dataset.seriesId = row.series_id;
      input.dataset.file = row.file;
      cell.append(input);
      tr.append(cell);
      table.append(tr);
    }
    target.append(table);
    const save = document.createElement('button');
    save.type = 'button';
    save.className = 'button';
    save.textContent = 'Save mapping overrides';
    save.addEventListener('click', () => perform(save, async () => {
      const overrides = [...table.querySelectorAll('input')].map(input => ({
        series_id: input.dataset.seriesId, file: input.dataset.file, override: input.value.trim()
      }));
      const result = await api('overrides', {work: value('dicom-work'), overrides});
      output.textContent = 'Saved ' + result.updated + ' mapping row(s). Review again before Assemble BIDS.';
      return result;
    }));
    target.append(save);
  }

  byId('tab-bids').addEventListener('click', () => switchTab('bids'));
  byId('tab-dicom').addEventListener('click', () => switchTab('dicom'));
  document.querySelectorAll('[data-quick]').forEach(button => button.addEventListener('click', () => selectInput(button.dataset.quick)));
  byId('quick-qc-btn').addEventListener('click', () => {
    openControls();
    byId('qc-btn').click();
  });
  byId('controls-toggle').addEventListener('click', () => {
    if (byId('controls').classList.contains('open')) {
      byId('controls').classList.remove('open');
      byId('controls-toggle').setAttribute('aria-expanded', 'false');
      byId('controls-toggle').textContent = 'Show project details and local actions ↓';
    } else openControls();
  });
  function switchTab(which) {
    byId('bids-panel').hidden = which !== 'bids';
    byId('dicom-panel').hidden = which !== 'dicom';
    for (const mode of ['bids', 'dicom']) {
      const button = byId('tab-' + mode);
      button.classList.toggle('selected', mode === which);
      button.setAttribute('aria-selected', String(mode === which));
    }
  }

  byId('inventory-btn').addEventListener('click', event => perform(event.currentTarget, async () => {
    const result = await api('inventory', {project: value('project-path')});
    output.textContent = result.sessions + ' session(s) → ' + result.index;
    return result;
  }));
  byId('plan-btn').addEventListener('click', event => perform(event.currentTarget, async () => {
    const result = await api('plan', {project: value('project-path')});
    showPlan(result);
    output.textContent = 'Plan ready. Review each modality before running.';
    return result;
  }));
  byId('create-project-btn').addEventListener('click', event => perform(event.currentTarget, async () => {
    const modalities = [...document.querySelectorAll('input[name="modality"]:checked')].map(box => box.value);
    const result = await api('project', {
      project: value('new-project'), name: value('new-name'), bids: value('new-bids'),
      output: value('new-output'), fs_license: value('new-license'), modalities
    });
    byId('project-path').value = result.project;
    output.textContent = result.message;
    return result;
  }));
  byId('run-btn').addEventListener('click', event => perform(event.currentTarget, async () => {
    const project = value('project-path');
    const result = await api('job_start', {project});
    rememberProject(project);
    output.textContent = 'Local processing started. You can close this page and return to view progress while the local workbench remains running.';
    trackJob(project, result);
    return result;
  }));
  byId('qc-btn').addEventListener('click', event => perform(event.currentTarget, async () => {
    const result = await api('qc', {project: value('project-path')});
    output.textContent = result.routes.map(route =>
      `${route.modality}: ${route.attention} · ${route.run_records} run record(s) · ${route.native_html_reports} native HTML report(s)` +
      (route.eeg_flagged_recordings ? ` · ${route.eeg_flagged_recordings} flagged EEG recording(s)` : '') +
      (route.review_items.length ? '\n  ' + route.review_items.join('\n  ') : '') +
      (route.native_report_files.length ? '\n  Reports: ' + route.native_report_files.join(', ') : '') +
      (Object.keys(route.latest_decisions).length ? '\n  Decisions: ' + JSON.stringify(route.latest_decisions) : '')
    ).join('\n') + '\nEvidence index: ' + result.file;
    return result;
  }));
  byId('vision-list-btn').addEventListener('click', event => perform(event.currentTarget, async () => {
    const result = await api('vision_images', {project: value('project-path')});
    const list = byId('vision-images');
    list.replaceChildren();
    byId('vision-confirm').checked = false;
    byId('vision-warning').textContent = result.warning + ' No image is sent when listing or collecting QC evidence.';
    if (!result.images.length) {
      list.textContent = 'No supported PNG, JPEG, WebP or generated SVG QC overlays found in this project output.';
      return result;
    }
    result.images.forEach(image => {
      const label = document.createElement('label');
      label.className = 'wb-vision-item';
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.value = image.path;
      checkbox.addEventListener('change', () => { byId('vision-confirm').checked = false; });
      label.append(checkbox, document.createTextNode(` ${image.path} (${(image.bytes / 1048576).toFixed(2)} MB)`));
      list.append(label);
    });
    return result;
  }));
  byId('vision-send-btn').addEventListener('click', event => perform(event.currentTarget, async () => {
    const images = [...byId('vision-images').querySelectorAll('input:checked')].map(input => input.value);
    if (!images.length || images.length > 4) throw new Error('Select 1 to 4 QC images.');
    if (!byId('vision-confirm').checked) throw new Error('Confirm the image token and API cost warning before sending.');
    if (!value('chat-provider')) throw new Error('Choose an AI provider in Optional AI Q&A provider.');
    const result = await api('vision_review', {
      project: value('project-path'), provider: value('chat-provider'), model: value('chat-model'),
      api_url: value('chat-url'), api_key: value('chat-key'),
      question: value('vision-question'), images, confirmed: true
    });
    byId('vision-confirm').checked = false;
    latestAiReviewId = result.review_id;
    byId('vision-result').textContent = result.answer;
    output.textContent = `AI observation ${result.review_id} saved locally with the selected QC figures. A researcher can record the decision below.`;
    const modalities = [...new Set(result.images.map(name => name.split('/')[0]))];
    if (modalities.length === 1 && [...byId('review-modality').options].some(option => option.value === modalities[0])) {
      byId('review-modality').value = modalities[0];
    }
    return result;
  }));
  byId('review-save-btn').addEventListener('click', event => perform(event.currentTarget, async () => {
    const evidence = [...byId('vision-images').querySelectorAll('input:checked')].map(input => input.value);
    const result = await api('qc_review', {
      project: value('project-path'), modality: value('review-modality'),
      target: value('review-target'), decision: value('review-decision'),
      note: value('review-note'), evidence, ai_review_id: latestAiReviewId
    });
    byId('review-result').textContent = `${result.review.decision} recorded for ${result.review.modality} / ${result.review.target}.\n${result.file}`;
    output.textContent = byId('review-result').textContent;
    return result;
  }));
  byId('review-modality').addEventListener('change', () => { latestAiReviewId = ''; });
  byId('package-btn').addEventListener('click', event => perform(event.currentTarget, async () => {
    const result = await api('package', {project: value('project-path')});
    output.textContent = 'Local archives:\n' + result.archives.join('\n');
    return result;
  }));
  document.querySelectorAll('[data-dicom]').forEach(button => {
    button.addEventListener('click', () => perform(button, async () => {
      const stage = button.dataset.dicom;
      const fields = dicomFields();
      if (stage === 'mapping') {
        const result = await api('mapping', {work: fields.work});
        showMapping(result.rows);
        output.textContent = 'Review proposed labels and edit overrides if needed.';
        return result;
      }
      const result = await api('dicom', {stage, ...fields});
      output.textContent = result.output || 'Stage complete.';
      if (stage === 'classify') {
        const mapping = await api('mapping', {work: fields.work});
        showMapping(mapping.rows);
      }
      if (stage === 'assemble') {
        byId('new-bids').value = fields.out;
        switchTab('bids');
        byId('project-step').open = true;
      }
      return result;
    }));
  });
  byId('chat-form').addEventListener('submit', async event => {
    event.preventDefault();
    const question = value('chat-question');
    if (!question) return;
    clearAgentProposal();
    const button = event.currentTarget.querySelector('button');
    button.disabled = true;
    message(question, 'user');
    byId('chat-question').value = '';
    try {
      if (!value('chat-provider') || (guide !== 'choose' && guide !== 'done') ||
          /^(?:i have\s+)?(?:dicom|bids)$/i.test(question)) {
        await guidedAnswer(question);
        return;
      }
      const answer = await api('agent', {
        project: value('project-path'),
        provider: value('chat-provider'), model: value('chat-model'),
        api_url: value('chat-url'), api_key: value('chat-key'),
        question
      });
      message(answer.answer);
      if (answer.action === 'plan' || answer.requires_confirmation) {
        showPlan(answer.requires_confirmation ? answer.plan : answer.result);
        openControls();
      }
      if (answer.requires_confirmation) {
        pendingAgent = {action: answer.action, project: value('project-path')};
        byId('agent-proposal-text').textContent =
          `${answer.action === 'run_all' ? 'Process ready modalities, collect QC and package' : 'Package existing outputs'} for ${pendingAgent.project}?`;
        byId('agent-proposal').hidden = false;
      } else if (answer.action === 'inventory') {
        output.textContent = answer.answer;
      } else if (answer.action === 'qc') {
        output.textContent = answer.answer;
      } else if (answer.action === 'job_status') {
        trackJob(value('project-path'), answer.result);
        openControls();
      }
    } catch (error) {
      message(error.message);
    } finally {
      button.disabled = false;
    }
  });

  byId('agent-confirm').addEventListener('click', async event => {
    if (!pendingAgent) return;
    const proposal = pendingAgent;
    clearAgentProposal();
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const result = await api('agent_execute', {
        project: proposal.project, proposed_action: proposal.action, confirmed: true,
        background: proposal.action === 'run_all'
      });
      message(result.answer);
      output.textContent = result.answer;
      if (result.job) {
        rememberProject(proposal.project);
        trackJob(proposal.project, result.job);
      }
    } catch (error) {
      message(error.message);
    } finally {
      button.disabled = false;
    }
  });
  byId('agent-cancel').addEventListener('click', () => {
    clearAgentProposal();
    message('Local action cancelled.');
  });

  fetch('/api/health', {cache: 'no-store'}).then(async response => {
    if (!response.ok) throw new Error('No local workbench');
    const data = await response.json();
    if (data.mode !== 'local' || !data.token) throw new Error('No local workbench');
    token = data.token;
    ready = true;
    byId('chat-key').disabled = false;
    status.textContent = 'Local workbench ready';
    const previous = previousProject();
    if (previous) {
      byId('project-path').value = previous;
      trackJob(previous);
    }
  }).catch(() => {
    status.textContent = 'Public preview';
    byId('public-note').hidden = false;
    byId('run-btn').disabled = true;
  });
})();

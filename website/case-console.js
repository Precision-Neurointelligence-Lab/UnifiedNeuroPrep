// Interactive visual walkthrough. The images are bundled in assets/case_study.
(function () {
  const routes = {
    smri: { name: 'sMRI', steps: [
      ['Input', 'T1w anatomy', 'Start with the structural scan and its BIDS metadata.', 't1_raw.png'],
      ['Preflight', 'Check the anatomy', 'Inspect the input, orientation and available metadata before processing.', 't1_raw.png'],
      ['Process', 'FreeSurfer reconstruction', 'Run FreeSurfer from the T1w scan, then organize cortical thickness, surface area, volume and segmentation measures.', 't1_brain.png'],
      ['Map', 'Standard space', 'Review nonlinear and affine views of the processed anatomy and its regional tables.', 't1_mni.png'],
      ['Review', 'Anatomy QC', 'Inspect the native report and compare anatomical boundaries with the scan.', 't1_affine.png']
    ]},
    fmri: { name: 'Resting fMRI', steps: [
      ['Input', 'BOLD and T1w', 'The resting BOLD run is paired with anatomical imaging.', 'bold_raw.png'],
      ['Preflight', 'Check scan metadata', 'Review timing, task label and available correction information.', 'bold_raw.png'],
      ['Process', 'Align and correct', 'fMRIPrep estimates motion, alignment and confounds.', 't1_brain.png'],
      ['Summarize', 'Regional signals', 'A configured atlas route derives regional time series and connectivity.', 'bold_raw.png'],
      ['Review', 'Function QC', 'Inspect the native report, confounds and motion summary.', 't1_brain.png']
    ]},
    dwi: { name: 'DWI', steps: [
      ['Input', 'Diffusion images', 'Start with b=0, diffusion volumes and gradient sidecars.', 'dwi_b0.png'],
      ['Preflight', 'Check gradients', 'Validate gradient files and acquisition metadata.', 'dwi_b1000.png'],
      ['Process', 'Correct the series', 'QSIPrep corrects motion and distortion and aligns the scan to anatomy.', 'dwi_ref.png'],
      ['Reconstruct', 'Model connections', 'A configured reconstruction can estimate diffusion features and connections.', 'dwi_ref.png'],
      ['Review', 'Diffusion QC', 'Inspect the native report, reference image and derivative completeness.', 'dwi_ref.png']
    ]},
    eeg: { name: 'EEG', steps: [
      ['Input', 'EEG recording', 'Read a BIDS EEG recording and its channels and events.', 'eeg_raw.png'],
      ['Preflight', 'Check channels and events', 'Inspect sampling, channel types and available condition labels.', 'eeg_raw.png'],
      ['Process', 'Clean the signal', 'The advanced EEG route separates eye states and removes flagged artifacts.', 'eeg_clean.png'],
      ['Summarize', 'Rhythms and sources', 'Spectral, scalp and source views describe the processed recording.', 'eeg_topo.jpg'],
      ['Review', 'EEG QC', 'Compare raw and clean traces, components and spectral summaries.', 'eeg_psd_ica.jpg']
    ]},
    flair: { name: 'FLAIR / WMH', steps: [
      ['Input', 'T1w and FLAIR', 'A structural scan and FLAIR image form the paired input.', 'flair_raw.png'],
      ['Preflight', 'Check the pair', 'Inspect orientation, completeness and the selected images.', 'flair_t1.png'],
      ['Process', 'Segment lesions', 'LST-AI estimates white matter hyperintensity probability.', 'flair_wmh.png'],
      ['Map', 'Review anatomy', 'Compare lesion output with brain coverage and anatomy.', 'flair_strip.png'],
      ['Review', 'WMH QC', 'Check mask coverage, alignment and lesion volumes.', 'flair_wmh.png']
    ]}
  };
  const products = {
    smri: 'FreeSurfer cortical thickness, area and volume tables; segmentation measures; native and standard-space T1w images; anatomical report and QC.',
    fmri: 'Corrected BOLD, confounds, regional time series and atlas FC matrices; motion and registration QC.',
    dwi: 'Corrected DWI, tractography and configured MRtrix or DSI Studio atlas SC matrices; gradient, alignment and matrix QC.',
    eeg: 'Cleaned signals, channel and band features, spectra and source views from the specialized route; signal QC.',
    flair: 'WMH probability and mask images, regional lesion measures and segmentation QC.'
  };
  const derivativeNames = {smri: 'FreeSurfer output', fmri: 'fMRIPrep output', dwi: 'QSIPrep output', eeg: 'cleaned EEG', flair: 'LST-AI output'};
  const accents = {smri: '#eb6834', fmri: '#2a78d6', dwi: '#1baf7a', eeg: '#8a5cc7', flair: '#eda100'};
  const $ = id => document.getElementById(id);
  const mod = $('mod'), rail = $('rail'), image = $('case-image');
  let current = 'fmri', index = -1, mode = 'auto', entry = 'dicom', timer = null;
  const order = Object.keys(routes);
  mod.innerHTML = order.map(key => `<button type="button" data-v="${key}" aria-pressed="${key === current}">${routes[key].name}</button>`).join('');
  const atlases = window.UNP_CASE_ATLASES || [];
  const atlasSelect = $('atlas-select');
  atlasSelect.innerHTML = atlases.map((atlas, i) => `<option value="${i}">${atlas.name} · ${atlas.n} regions</option>`).join('');
  function drawMatrix() {
    const atlas = atlases[Number(atlasSelect.value) || 0];
    if (!atlas) return;
    const kind = current === 'dwi' ? 'sc' : 'fc';
    const canvas = $('atlas-matrix');
    const ctx = canvas.getContext('2d');
    const picture = new Image();
    picture.onload = () => {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(picture, 0, 0, canvas.width, canvas.height);
      const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height);
      const stops = kind === 'fc'
        ? [[12, 34, 72], [26, 87, 148], [44, 151, 192], [124, 212, 220], [243, 248, 250]]
        : [[38, 24, 77], [88, 45, 125], [163, 80, 143], [230, 139, 100], [255, 213, 119]];
      for (let i = 0; i < pixels.data.length; i += 4) {
        const value = pixels.data[i] / 255 * (stops.length - 1);
        const start = Math.min(stops.length - 2, Math.floor(value));
        const blend = value - start;
        for (let channel = 0; channel < 3; channel++)
          pixels.data[i + channel] = stops[start][channel] * (1 - blend) + stops[start + 1][channel] * blend;
      }
      ctx.putImageData(pixels, 0, 0);
    };
    picture.src = atlas[kind];
    $('matrix-title').textContent = kind === 'fc' ? 'Functional connectivity' : 'Structural connectivity';
    $('matrix-caption').textContent = atlas.name + ' · ' + atlas.n + ' regions · ' + (kind === 'fc' ? 'correlation matrix' : 'streamline matrix');
    canvas.setAttribute('aria-label', $('matrix-caption').textContent);
  }
  atlasSelect.addEventListener('change', drawMatrix);

  function stop() { if (timer) clearInterval(timer); timer = null; }
  function render() {
    const route = routes[current], steps = route.steps;
    $('console').style.setProperty('--case-accent', accents[current]);
    $('derivative-entry').textContent = derivativeNames[current];
    [...mod.querySelectorAll('button')].forEach(button => button.setAttribute('aria-pressed', button.dataset.v === current));
    rail.innerHTML = steps.map((step, n) => `<button type="button" class="node ${n < index ? 'done' : ''} ${n === index ? 'sel' : ''}" data-i="${n}"><span class="c">${n < index ? '✓' : n + 1}</span><span class="t">${step[0]}</span><span class="s">${step[1]}</span></button>`).join('');
    const step = steps[Math.max(index, 0)];
    image.src = 'assets/case_study/' + step[3];
    image.alt = route.name + ': ' + step[1];
    $('step-tag').textContent = index < 0 ? 'Ready' : step[0];
    $('step-title').textContent = index < 0 ? route.name + ' · one session' : step[1];
    $('step-description').textContent = index < 0 ? 'Inspect the output below, then use Run to follow the processing stages and QC review.' : step[2];
    $('stage-preview').hidden = index >= 0;
    $('stage-preview').innerHTML = index < 0 ? steps.map((item, n) => `<li><span>${String(n + 1).padStart(2, '0')}</span><b>${item[1]}</b><small>${item[0]}</small></li>`).join('') : '';
    $('case-products').textContent = products[current];
    $('cmd').textContent = entry === 'dicom' ? 'DICOM → BIDS → ' + route.name + ' → QC → local package' :
      entry === 'deriv' ? 'Existing ' + derivativeNames[current] + ' → downstream products → QC → local package' :
      'BIDS → ' + route.name + ' → QC → local package';
    const percent = index < 0 ? 0 : Math.round((index + 1) / steps.length * 100);
    $('pbar').style.width = percent + '%';
    $('ppct').textContent = percent + '%';
    $('pstage').textContent = index < 0 ? 'Ready. Press Run.' : index === steps.length - 1 ? 'Review reached.' : step[0] + ' · ' + step[1];
    $('go').textContent = index === steps.length - 1 ? '↻ Again' : timer ? 'Pause' : index < 0 ? '▶ Run' : 'Next →';
    $('log').textContent = index < 0 ? 'Choose a modality, then use Run, Step or the stage buttons.' : 'Stage ' + (index + 1) + '/' + steps.length + ': ' + step[2];
    $('matrix-panel').hidden = !((current === 'fmri' || current === 'dwi') && (index < 0 || index >= 3));
    image.hidden = !$('matrix-panel').hidden;
    if (!$('matrix-panel').hidden) drawMatrix();
  }
  function advance() {
    if (index >= routes[current].steps.length - 1) { stop(); index = -1; render(); return; }
    index += 1;
    if (index === routes[current].steps.length - 1) stop();
    render();
  }
  $('go').addEventListener('click', () => {
    if (timer) { stop(); render(); return; }
    if (index === routes[current].steps.length - 1) { index = -1; render(); }
    advance();
    if (mode === 'auto' && index < routes[current].steps.length - 1) timer = setInterval(advance, 1700);
    render();
  });
  $('reset').addEventListener('click', () => { stop(); index = -1; render(); });
  $('present').addEventListener('click', () => { if (document.fullscreenElement) document.exitFullscreen(); else $('console').requestFullscreen(); });
  mod.addEventListener('click', event => { const button = event.target.closest('button[data-v]'); if (!button) return; stop(); current = button.dataset.v; index = -1; render(); });
  $('entry').addEventListener('click', event => { const button = event.target.closest('button[data-v]'); if (!button) return; stop(); entry = button.dataset.v; index = entry === 'deriv' ? 3 : -1; [...$('entry').querySelectorAll('button')].forEach(item => item.setAttribute('aria-pressed', item === button)); render(); });
  $('play').addEventListener('click', event => { const button = event.target.closest('button[data-v]'); if (!button) return; stop(); mode = button.dataset.v; [...$('play').querySelectorAll('button')].forEach(item => item.setAttribute('aria-pressed', item === button)); render(); });
  rail.addEventListener('click', event => { const button = event.target.closest('button[data-i]'); if (!button) return; stop(); index = Number(button.dataset.i); render(); });
  document.addEventListener('keydown', event => {
    if (event.target.matches('input,textarea')) return;
    if (event.key.toLowerCase() === 'r') { stop(); index = -1; render(); }
    if (event.key.toLowerCase() === 'f') $('present').click();
  });
  render();
})();

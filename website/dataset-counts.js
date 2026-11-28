// Dataset bubbles on the Home page. Rules for adding or updating a dataset:
// 1. One entry per study: { name, subjects, about }. The page recomputes the
//    dataset count, the subject total and the bubble layout automatically.
// 2. subjects = subjects in the lab Box index, or in the BIDS view being
//    processed for studies still running. Public cohorts (ABCD) use the
//    official release count. Totals add study-subject entries.
//    With several modalities, subjects = every subject in the package (any
//    modality), not only the largest modality.
// 3. about = ONE short English sentence (about 80 characters or fewer) saying
//    who was scanned; verify it from dataset_description.json, the README or
//    the paper, never guess. It shows when a bubble is hovered or tapped.
// 4. Finished and still-processing studies look the same; never write
//    "processing" or status text on the page.
// 5. Small OpenNeuro / CoRR / FCON1000 studies (<= 100 subjects) go inside the OpenNeuro,
//    CoRR or FCON1000 entry as unlabeled children counts; a study or site with more than
//    100 subjects gets its own bubble.
// 6. Keep the page text minimal: no extra notes under the chart.
// 7. The dataset count is the same on Home and on the Datasets page: every child
//    study or site of an umbrella counts as one dataset (window.UNPDatasetTotal).
// 8. Every NEW entry (or new umbrella part in dataset-details.js) gets added: 'YYYY-MM-DD'
//    (the day it joins the atlas) for the "Recently added" sort on the Datasets page.
// 9. A study whose people are all in another entry (same participants released twice) may
//    get its own bubble and card with counted: false and overlap: '<other entry>': it is
//    shown, but never added to the dataset count or the subject total (UNPCounted), and
//    both cards say which entry they overlap with.
// Counts checked 2026-12-28.
window.UNP_DATASET_COUNTS = [
  { name: 'A4', subjects: 1787, about: 'Alzheimer\'s prevention trial in older adults with elevated amyloid.' },
  { name: 'ABCD', subjects: 11860, about: 'U.S. children recruited at ages 9–10 and followed through adolescence.', countLabel: 'participants in public release 7.1' },
  { name: 'ABIDE I', subjects: 1102, about: 'Multi-site autism and typically developing comparison sample.' },
  { name: 'ABIDE II', subjects: 1048, about: 'Second multi-site release of autism and comparison participants.' },
  { name: 'ADHD-200', subjects: 959, about: 'Children and adolescents with and without ADHD from eight sites.' },
  { name: 'ADNI', subjects: 1570, about: 'Older adults across normal aging, mild cognitive impairment and Alzheimer\'s.' },
  { name: 'AHEAD', subjects: 1588, about: 'AHEAD 3-45 trial of cognitively unimpaired adults at risk of Alzheimer\'s.' },
  { name: 'ALLFTD', subjects: 1767, about: 'Frontotemporal lobar degeneration patients and family members.' },
  { name: 'AMP SCZ', subjects: 1159, about: 'Young people at clinical high risk for psychosis, worldwide.' },
  { name: 'AOMIC PIOP1', subjects: 216, about: 'Amsterdam university students (Population Imaging of Psychology 1).' },
  { name: 'AOMIC PIOP2', subjects: 226, about: 'Amsterdam university students (Population Imaging of Psychology 2).' },
  { name: 'ARC', subjects: 229, about: 'Chronic stroke survivors with aphasia.' },
  { name: 'AURORA', subjects: 287, about: 'Adults scanned after emergency care for trauma.' },
  { name: 'BSNIP1', subjects: 1090, about: 'Psychosis patients, their relatives and healthy controls.' },
  { name: 'BSNIP2', subjects: 742, about: 'Second BSNIP cohort of psychosis patients, relatives and controls.' },
  { name: 'Brazil Dystonia', subjects: 91, about: 'People with focal dystonia and healthy controls from Brazil.' },
  { name: 'CAT-D', subjects: 130, about: 'NIMH study of adolescent depression.' },
  { name: 'Cam-CAN', subjects: 653, about: 'Cambridge adult lifespan cohort, ages 18–88.' },
  { name: 'CoRR', subjects: 705, about: 'Multi-site test–retest scans for reliability research.', children: [57, 61, 48, 30, 28, 22, 30, 35, 22, 13, 30, 54, 25, 20, 27, 23, 80, 100] },
  { name: 'COAST', subjects: 271, about: 'Two-site single-visit MRI cohort.' },
  { name: 'Dallas', subjects: 463, about: 'Dallas Lifespan Brain Study of adults aged 21–89.' },
  { name: 'EMBARC', subjects: 328, about: 'Adults with recurrent depression in a sertraline vs placebo trial.', added: '2026-12-10' },
  { name: 'GSP', subjects: 1570, about: 'Brain Genomics Superstruct Project of healthy young adults.' },
  { name: 'HABS', subjects: 284, about: 'Harvard Aging Brain Study of cognitively normal older adults.' },
  { name: 'HCP-A', subjects: 1390, about: 'Human Connectome Project in healthy aging adults.' },
  { name: 'HCP-YA', subjects: 1113, about: 'Human Connectome Project in healthy young adults, including twins.' },
  { name: 'HBCD', subjects: 2011, about: 'U.S. infants followed from birth through early childhood.', source: 'available derivatives' },
  { name: 'HRV-ER', subjects: 176, about: 'Heart-rate-variability biofeedback and emotion regulation in adults.' },
  { name: 'LEMON', subjects: 318, about: 'Leipzig mind–brain–body study of young and older adults.' },
  { name: 'MICA-MICs', subjects: 50, about: 'Montreal healthy adults with multimodal connectomics.' },
  { name: 'MIDUS', subjects: 316, about: 'Midlife in the United States neuroscience project.' },
  { name: 'NACC', subjects: 1301, about: 'MRI from U.S. Alzheimer\'s Disease Research Centers.' },
  { name: 'NAPLS3', subjects: 664, about: 'Youth at clinical high risk for psychosis.' },
  { name: 'NEBULA101', subjects: 101, about: 'Healthy multilingual adults.' },
  { name: 'NIMH Healthy', subjects: 218, about: 'NIMH healthy research volunteers.' },
  { name: 'NKI-RS', subjects: 1325, about: 'Community lifespan sample from Rockland, New York.' },
  { name: 'NTB infant', subjects: 61, about: 'Awake infant fMRI from the Turk-Browne lab.' },
  { name: 'NYU CUD', subjects: 29, about: 'Cocaine use disorder and comparison participants.' },
  { name: 'OASIS3', subjects: 1376, about: 'Longitudinal aging and Alzheimer\'s cohort from Washington University.' },
  { name: 'ON-Harmony', subjects: 20, about: 'The same people scanned on several scanners for harmonization.' },
  { name: 'OpenNeuro', subjects: 1259, about: 'Smaller OpenNeuro studies grouped together.', children: [64, 65, 72, 83, 50, 92, 58, 12, 81, 88, 66, 42, 70, 49, 76, 96, 50, 80, 65] },
  { name: 'Oregon ADHD1000', subjects: 645, about: 'Children with and without ADHD followed over time.' },
  { name: 'PAN', subjects: 1139, about: 'Healthy Minds for Life: adults aged 50–79 at four sites.' },
  { name: 'PEARL-Neuro', subjects: 69, about: 'Middle-aged adults genotyped for Alzheimer\'s risk genes.', source: 'available derivatives' },
  { name: 'PING', subjects: 746, about: 'Pediatric Imaging, Neurocognition and Genetics, ages 3–20.' },
  { name: 'Pointer', subjects: 983, about: 'U.S. POINTER lifestyle trial for older adults at risk of cognitive decline.' },
  { name: 'PPMI', subjects: 2256, about: 'Parkinson\'s Progression Markers Initiative.' },
  { name: 'PREVENT-AD', subjects: 344, about: 'Older adults with a family history of Alzheimer\'s.' },
  { name: 'PennLEAD', subjects: 132, about: 'Longitudinal study of youth aged 8–16.' },
  { name: 'QTAB', subjects: 417, about: 'Queensland Twin Adolescent Brain project.' },
  { name: 'RBC-CCNP', subjects: 195, about: 'Chinese Color Nest Project of children and adolescents.' },
  { name: 'RBC-PNC', subjects: 1598, about: 'Philadelphia Neurodevelopmental Cohort, ages 8–23.' },
  { name: 'SALD', subjects: 494, about: 'Southwest University adult lifespan sample, ages 19–80.' },
  { name: 'SLIM', subjects: 591, about: 'Southwest University young adults scanned repeatedly.' },
  { name: 'CoRR SWU4', subjects: 234, about: 'Southwest University students scanned twice one year apart; the same people as SLIM.', counted: false, overlap: 'SLIM', added: '2026-12-28' },
  { name: 'SUDMEX-CONN', subjects: 144, about: 'Cocaine use disorder and controls from Mexico.' },
  { name: 'SUD Mexico rTMS', subjects: 53, about: 'rTMS treatment trial for cocaine use disorder in Mexico.' },
  { name: 'TCP', subjects: 241, about: 'Transdiagnostic Connectome Project of psychiatric patients and controls.' },
  { name: 'UCLA CNP', subjects: 265, about: 'Schizophrenia, bipolar disorder, ADHD and healthy controls.' },
  { name: 'WU120', subjects: 120, about: 'Healthy young adults with resting-state scans.' },
  { name: 'Yale Highres', subjects: 119, about: 'Healthy adults with long high-resolution resting-state scans.' },
  { name: 'Yale NeuroConnect', subjects: 410, about: 'Yale resting-state connectivity study of adults.' },
  { name: 'Partly Cloudy', subjects: 155, about: 'Children and adults watching a short animated film.', source: 'available derivatives' },
  { name: 'openDBS', subjects: 14, about: 'Deep brain stimulation patients scanned with stimulation off and on.' },
  { name: 'SRPBS', subjects: 1410, about: 'Japanese multi-site psychiatric disorders and healthy controls.' },
  { name: 'SRPBS Traveling Subjects', subjects: 9, about: 'Nine healthy men scanned at up to 12 Japanese sites for harmonization.', added: '2026-12-12' },
  { name: 'Calgary Preschool', subjects: 125, about: 'Typically developing Calgary children aged 2–13, scanned yearly while watching movies.', added: '2026-12-13' },
  { name: 'HBN', subjects: 3305, about: 'Healthy Brain Network: New York children and adolescents aged 5–21.' },
  { name: 'BrainLat', subjects: 574, about: 'Latin American multi-site study of neurodegenerative diseases.' },
  { name: 'NSPN', subjects: 305, about: 'UK adolescents and young adults aged 14–26.' },
  { name: 'Synesthesia', subjects: 126, about: 'People with synesthesia and controls.' },
  { name: 'Yale Lowres', subjects: 100, about: 'Healthy adults with long standard-resolution resting-state scans.' },
  { name: 'QTIM', subjects: 1202, about: 'Queensland twins and siblings aged 12–30, mostly young adults.' },
  { name: 'BIND', subjects: 156, about: 'Patients and controls with clinical MRI from U.S. academic medical centers.' },
  { name: 'SelfRegulation', subjects: 107, about: 'Healthy adults scanned at rest and during self-regulation tasks.' },
  { name: 'FCON1000', subjects: 519, about: '1000 Functional Connectomes Project volunteers from many sites.', children: [55, 21, 23, 20, 26, 46, 25, 20, 18, 22, 19, 24, 36, 16, 20, 17, 31, 80] },
  { name: 'FCON1000 Beijing', subjects: 192, about: 'Beijing volunteers aged 18–26 from the 1000 Functional Connectomes Project.' },
  { name: 'FCON1000 Cambridge', subjects: 197, about: 'Cambridge volunteers aged 18–30 from the 1000 Functional Connectomes Project.' },
  { name: 'FCON1000 Oulu', subjects: 102, about: 'Volunteers aged 20–23 from Oulu, Finland (1000 Functional Connectomes).' },
  { name: 'CAN-BIND', subjects: 259, about: 'Canadian adults with depression treated with escitalopram, and healthy controls.', added: '2026-12-14' },
  { name: 'ACT', subjects: 151, about: 'Older adults with amnestic MCI in an exercise and cognitive training trial.', added: '2026-12-19' },
  { name: 'BREATHE', subjects: 144, about: 'Older adults with MCI in a breathing and cognitive training trial.', added: '2026-12-19' },
  { name: 'CogTE', subjects: 83, about: 'Older adults with amnestic MCI in a speed-of-processing training trial.', added: '2026-12-19' },
  { name: 'pSOPT', subjects: 54, about: 'Older adults with MCI in a personalized cognitive training trial.', added: '2026-12-19' },
  { name: 'CHCP', subjects: 361, about: 'Chinese Human Connectome Project of healthy adults aged 18–79.', added: '2026-12-14' },
  { name: 'RBC-BHRC', subjects: 610, about: 'Brazilian school children at high or random risk for psychiatric disorders.', added: '2026-12-14' },
];

// Entries that count in the totals (rule 9: counted: false = the same people as another entry).
window.UNPCounted = function (item) {
  return !!item && item.counted !== false;
};

// Number of datasets: umbrella children count one each (same rows as datasets.html).
window.UNPDatasetTotal = function (counts) {
  return (counts || window.UNP_DATASET_COUNTS || []).filter(window.UNPCounted).reduce(
    (sum, item) => sum + (item.children && item.children.length ? item.children.length : 1), 0);
};

// Number of subjects: counted entries only (rule 9).
window.UNPSubjectTotal = function (counts) {
  return (counts || window.UNP_DATASET_COUNTS || []).filter(window.UNPCounted).reduce(
    (sum, item) => sum + item.subjects, 0);
};

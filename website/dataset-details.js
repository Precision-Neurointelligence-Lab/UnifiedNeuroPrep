// Dataset card details (proposed 2026-12-09). One entry per name in dataset-counts.js.
// Facts verified; evidence per field in details_evidence.tsv. Missing facts are omitted.
window.UNP_DATASET_DETAILS = {
  "A4": {
    "design": "longitudinal (repeated MRI visits); cognitively normal older adults screened for amyloid (A4: elevated, LEARN: not elevated)",
    "treatment": "A4: randomized solanezumab vs placebo; LEARN: observational, untreated",
    "sites": 67,
    "ages": "65–85 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "rest fMRI",
      "DWI",
      "PET"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "genetics",
      "cognition",
      "clinical scales",
      "questionnaires",
      "biomarkers"
    ],
    "issues": [
      "Acquisition dates removed in de-identification; visit order known only from visit codes",
      "DWI released without b-values/b-vectors"
    ],
    "source": {
      "label": "A4/LEARN data portal (ATRI)",
      "access": "registration",
      "url": "https://www.a4studydata.org"
    },
    "paper": {
      "label": "Sperling et al. 2014, Science Translational Medicine",
      "url": "https://doi.org/10.1126/scitranslmed.3007941"
    }
  },
  "ABCD": {
    "design": "longitudinal (MRI every 2 years); U.S. children enrolled at 9–10 y and followed through adolescence",
    "sites": 21,
    "ages": "9–16 y",
    "category": "development",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "questionnaires",
      "genetics"
    ],
    "source": {
      "label": "NBDC Data Hub",
      "access": "application",
      "url": "https://www.nbdc-datahub.org/abcd-study"
    },
    "paper": {
      "label": "Casey et al. 2018, Developmental Cognitive Neuroscience",
      "url": "https://doi.org/10.1016/j.dcn.2018.03.001"
    }
  },
  "ABIDE I": {
    "design": "cross-sectional; autistic and typically developing children and adults",
    "sites": 17,
    "groups": "autism spectrum disorder and typical controls",
    "ages": "7–64 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "handedness"
    ],
    "issues": [
      "SliceTiming is missing for some sites (about 7% of runs) and stored in milliseconds in the per-subject sidecars",
      "One site (CMU_b) has a small BOLD field of view (94 mm in z); inferior cerebellum and temporal poles can be cut off",
      "A few scans are duplicated under different subject IDs"
    ],
    "source": {
      "label": "INDI / NITRC",
      "access": "registration",
      "url": "https://fcon_1000.projects.nitrc.org/indi/abide/abide_I.html"
    },
    "paper": {
      "label": "Di Martino et al. 2014, Molecular Psychiatry",
      "url": "https://doi.org/10.1038/mp.2013.78"
    }
  },
  "ABIDE II": {
    "design": "cross-sectional (two collections add a second visit 1–4 years later); autistic and typically developing participants",
    "sites": 19,
    "groups": "autism spectrum disorder and typical controls",
    "ages": "5–64 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "handedness",
      "clinical scales",
      "questionnaires"
    ],
    "issues": [
      "SliceTiming is missing for about 15% of sessions, and the released NYU_1 and NYU_2 arrays are swapped",
      "The first visit of the two longitudinal collections repeats the subjects' ABIDE I scans",
      "Two sites listed by ABIDE II are not in the INDI S3 release"
    ],
    "source": {
      "label": "INDI / NITRC",
      "access": "registration",
      "url": "https://fcon_1000.projects.nitrc.org/indi/abide/abide_II.html"
    },
    "paper": {
      "label": "Di Martino et al. 2017, Scientific Data",
      "url": "https://doi.org/10.1038/sdata.2017.10"
    }
  },
  "ADHD-200": {
    "design": "cross-sectional; children and adolescents with and without ADHD",
    "sites": 8,
    "groups": "ADHD and typically developing controls",
    "ages": "7–26 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales"
    ],
    "issues": [
      "Diagnosis was not released for one site's test-set participants (Brown)",
      "SliceTiming is missing for some runs",
      "Per-site participants.tsv IDs drop the leading zeros used in the image folder names"
    ],
    "source": {
      "label": "INDI / NITRC",
      "access": "registration",
      "url": "https://fcon_1000.projects.nitrc.org/indi/adhd200/"
    },
    "paper": {
      "label": "ADHD-200 Consortium 2012, Frontiers in Systems Neuroscience",
      "url": "https://doi.org/10.3389/fnsys.2012.00062"
    }
  },
  "ADNI": {
    "design": "longitudinal (up to 13 rest-fMRI visits); older adults from normal cognition to Alzheimer's dementia (ADNI GO/2/3 and ADNI4; ADNI3 participants continue into ADNI4)",
    "sites": 60,
    "groups": "cognitively normal, MCI and Alzheimer's dementia",
    "ages": "50–97 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI",
      "PET"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales",
      "genetics",
      "biomarkers"
    ],
    "issues": [
      "Some Philips rest BOLD sidecars give a wrong TR (6.02 or 2.25 s; true TR 3 s), about 1% of runs",
      "No SliceTiming in most GE and Philips rest runs (about 40% of runs)",
      "No field maps for rest BOLD",
      "ADNI4: sliceTiming corrupted or longer than TR in rest BOLD from a few sites",
      "ADNI4: some rest BOLD released as single 3D volumes instead of 4D series"
    ],
    "source": {
      "label": "LONI IDA (ADNI)",
      "access": "application",
      "url": "https://adni.loni.usc.edu/data-samples/adni-data/"
    },
    "paper": {
      "label": "Petersen et al. 2010, Neurology",
      "url": "https://doi.org/10.1212/WNL.0b013e3181cb3e25"
    }
  },
  "AHEAD": {
    "design": "cross-sectional (screening MRI of a prevention trial); cognitively unimpaired older adults with intermediate or elevated amyloid",
    "treatment": "screening (pre-randomization) MRI of a lecanemab vs placebo prevention trial",
    "ages": "55–80 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "PET"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "clinical scales",
      "genetics",
      "biomarkers",
      "questionnaires"
    ],
    "issues": [
      "Only the pre-randomization (screening) data are released; one rest run per participant (TR 3 s)"
    ],
    "source": {
      "label": "AHEAD study data portal (ACTC)",
      "access": "application",
      "url": "https://www.aheadstudydata.org"
    },
    "paper": {
      "label": "Rafii et al. 2023, Alzheimer's & Dementia",
      "url": "https://doi.org/10.1002/alz.12748"
    }
  },
  "ALLFTD": {
    "design": "longitudinal (up to 9 MRI visits); people with sporadic or familial FTLD syndromes, mutation carriers and family controls",
    "sites": 27,
    "groups": "bvFTD, PPA variants, PSP, CBS, MCI and clinically normal",
    "ages": "18–89 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "FLAIR",
      "rest fMRI",
      "DWI",
      "ASL",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "genetics",
      "clinical scales",
      "cognition",
      "handedness"
    ],
    "issues": [
      "Images refaced and DICOM headers stripped (no age or sex in headers)",
      "Philips and GE rest BOLD lack SliceTiming and phase-encoding direction; reverse-PE field maps in few sessions",
      "For newer images the LONI folder date can be 3–9 months before the DICOM scan date",
      "Some rest BOLD scans are stored twice on LONI (a later re-upload under a new image ID); the copy has the same SeriesNumber and AcquisitionTime — keep one"
    ],
    "source": {
      "label": "LONI IDA (ALLFTD)",
      "access": "application",
      "url": "https://www.allftd.org/data"
    },
    "paper": {
      "label": "Rosen et al. 2020, Alzheimer's & Dementia",
      "url": "https://doi.org/10.1002/alz.12004"
    }
  },
  "AMP SCZ": {
    "design": "longitudinal (baseline and ~2-month MRI in this release); youth at clinical high risk for psychosis and controls",
    "sites": 43,
    "groups": "clinical high risk for psychosis and healthy controls",
    "ages": "12–31 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales",
      "questionnaires"
    ],
    "issues": [
      "Raw field-map IntendedFor points only to the same-direction BOLD run (bids:: URIs); AP/PA pairs must be matched by run number",
      "Ages are only in NDA tables (no participants.tsv; session labels are scan dates)",
      "A few rest runs have no AP/PA field-map pair"
    ],
    "source": {
      "label": "NDA collection 3705",
      "access": "application",
      "url": "https://nda.nih.gov/edit_collection.html?id=3705"
    },
    "paper": {
      "label": "Wannan et al. 2024, Schizophrenia Bulletin",
      "url": "https://doi.org/10.1093/schbul/sbae011"
    }
  },
  "AOMIC PIOP1": {
    "design": "cross-sectional; healthy young adults (Amsterdam Open MRI Collection)",
    "ages": "18–26 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "DWI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "cognition",
      "questionnaires"
    ],
    "issues": [
      "No field maps in the release.",
      "About 3% of participants have no resting-state scan; age missing for a few."
    ],
    "source": {
      "label": "OpenNeuro ds002785",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds002785"
    },
    "paper": {
      "label": "Snoek et al. 2021, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-021-00870-6"
    }
  },
  "AOMIC PIOP2": {
    "design": "cross-sectional; healthy young adults (Amsterdam Open MRI Collection)",
    "ages": "18–26 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "cognition",
      "questionnaires"
    ],
    "source": {
      "label": "OpenNeuro ds002790",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds002790"
    },
    "paper": {
      "label": "Snoek et al. 2021, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-021-00870-6"
    }
  },
  "ARC": {
    "design": "longitudinal (up to 30 sessions); chronic stroke survivors with aphasia (Aphasia Recovery Cohort)",
    "groups": "chronic post-stroke aphasia",
    "ages": "29–92 y",
    "category": "neurological",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "rest fMRI",
      "task fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "clinical scales"
    ],
    "issues": [
      "No field maps in the release.",
      "Session labels are days since stroke; many resting-state sessions have no same-session T1w.",
      "Stroke lesion masks are provided (drawn on T2w); large lesions can break surface reconstruction."
    ],
    "source": {
      "label": "OpenNeuro ds004884",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds004884"
    },
    "paper": {
      "label": "Gibson et al. 2024, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-024-03819-7"
    }
  },
  "AURORA": {
    "design": "cross-sectional MRI about 2 weeks after trauma; adults recruited in U.S. emergency departments",
    "sites": 3,
    "ages": "18–70 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps"
    ],
    "phenotypes": [
      "age",
      "sex",
      "questionnaires"
    ],
    "issues": [
      "Field maps at two of the three imaging sites only.",
      "About half of the sessions have a second T1w (MPRAGE) of another sequence.",
      "Ages are at enrollment, about 2 weeks before the MRI; a few field maps have fewer slices than their magnitude images."
    ],
    "source": {
      "label": "NDA collection 2526",
      "access": "application",
      "url": "https://nda.nih.gov/edit_collection.html?id=2526"
    },
    "paper": {
      "label": "McLean et al. 2020, Molecular Psychiatry",
      "url": "https://doi.org/10.1038/s41380-019-0581-3"
    }
  },
  "BSNIP1": {
    "design": "cross-sectional (a few repeat scans); psychosis probands, their first-degree relatives and controls",
    "sites": 6,
    "groups": "schizophrenia, schizoaffective and psychotic bipolar disorder, relatives and healthy controls",
    "ages": "15–65 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "EEG"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales",
      "questionnaires"
    ],
    "issues": [
      "No field maps in the dataset",
      "Philips PAR/REC runs have no SliceTiming",
      "De-identified DICOMs carry no dates; visit dates come from the NDA records"
    ],
    "source": {
      "label": "NDA collection 2274",
      "access": "application",
      "url": "https://nda.nih.gov/edit_collection.html?id=2274"
    },
    "paper": {
      "label": "Tamminga et al. 2013, American Journal of Psychiatry",
      "url": "https://doi.org/10.1176/appi.ajp.2013.12101339"
    }
  },
  "BSNIP2": {
    "design": "cross-sectional with some follow-up (up to 3 visits); psychosis patients and controls",
    "sites": 5,
    "groups": "schizophrenia, schizoaffective and psychotic bipolar disorder and healthy controls",
    "ages": "18–61 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps",
      "EEG"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales",
      "questionnaires"
    ],
    "issues": [
      "Philips PAR/REC sessions have no field maps, no phase-encoding polarity and no SliceTiming (about 45% of sessions)",
      "Field-map types differ by scanner; GE B0 maps stored in Hz are phase-wrapped",
      "Some T1w series were converted twice (identical copies)"
    ],
    "source": {
      "label": "NDA collection 2165",
      "access": "application",
      "url": "https://nda.nih.gov/edit_collection.html?id=2165"
    },
    "paper": {
      "label": "Clementz et al. 2022, Schizophrenia Bulletin",
      "url": "https://doi.org/10.1093/schbul/sbab090"
    }
  },
  "Brazil Dystonia": {
    "design": "cross-sectional; adults with focal dystonia and healthy controls (São Paulo, Brazil)",
    "groups": "upper limb dystonia, cervical dystonia and healthy controls",
    "ages": "19–78 y",
    "category": "neurological",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "DWI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "clinical scales"
    ],
    "issues": [
      "No field maps for the BOLD runs (reverse phase-encoding only for DWI).",
      "One participant has no resting-state BOLD."
    ],
    "source": {
      "label": "OpenNeuro ds006395",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds006395"
    },
    "paper": {
      "label": "Marques Paulo et al. 2025, Parkinsonism & Related Disorders",
      "url": "https://doi.org/10.1016/j.parkreldis.2025.108096"
    }
  },
  "CAT-D": {
    "design": "longitudinal (up to 13 visits; patients every 4 months, controls yearly); adolescents with and without depression",
    "groups": "major depressive disorder and healthy volunteers",
    "ages": "14–19 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "clinical scales",
      "questionnaires"
    ],
    "issues": [
      "Multi-echo rest BOLD (4 echoes, TR 2.5 s)",
      "T1w sequence differs between sessions (MPRAGE, MPRAGE PURE, ABCD MPRAGE)",
      "Dates are shifted: ages are whole years at the first visit, intervals are exact"
    ],
    "source": {
      "label": "OpenNeuro ds004627",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds004627"
    },
    "paper": {
      "label": "Sadeghi et al. 2022, Journal of the American Academy of Child and Adolescent Psychiatry",
      "url": "https://doi.org/10.1016/j.jaac.2022.04.004"
    }
  },
  "Cam-CAN": {
    "design": "cross-sectional; population-based healthy adults across the lifespan",
    "ages": "18–88 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "MEG"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "cognition"
    ],
    "issues": [
      "Age is given at the Stage 1 home interview; scan dates are not released, so age at scan is slightly underestimated."
    ],
    "source": {
      "label": "Cam-CAN data portal (MRC CBU)",
      "access": "application",
      "url": "https://opendata.mrc-cbu.cam.ac.uk/projects/camcan/"
    },
    "paper": {
      "label": "Shafto et al. 2014, BMC Neurology",
      "url": "https://doi.org/10.1186/s12883-014-0204-1"
    }
  },
  "CoRR": {
    "design": "test–retest; 18 samples of mostly healthy volunteers, rescanned from minutes to years apart",
    "sites": 11,
    "ages": "10–84 y",
    "parts": [
      {
        "name": "BNU1",
        "subjects": 57,
        "about": "Healthy young adults at Beijing Normal University, scanned twice 6 weeks apart.",
        "design": "test–retest (2 sessions about 6 weeks apart; 2 rest scans in session 1); healthy right-handed young adults",
        "ages": "19–30 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "T2w",
          "rest fMRI",
          "DWI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "SliceTiming in the sidecar is in milliseconds, not seconds",
          "One retest T1w covers only half of the head"
        ],
        "source": {
          "label": "INDI CoRR BNU1",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/bnu_1.html"
        },
        "paper": {
          "label": "Lin et al. 2015, Scientific Data",
          "url": "https://doi.org/10.1038/sdata.2015.56"
        }
      },
      {
        "name": "BNU2",
        "subjects": 61,
        "about": "Healthy young adults at Beijing Normal University, scanned twice months apart.",
        "design": "test–retest (2 sessions at least 3 months apart); healthy young adults",
        "ages": "19–24 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "NIfTI header TR (2.0 s) disagrees with the sidecar TR (1.5 s) in about half of the runs",
          "SliceTiming in milliseconds and with fewer values than slices"
        ],
        "source": {
          "label": "INDI CoRR BNU2",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/bnu_2.html"
        }
      },
      {
        "name": "BNU3",
        "subjects": 48,
        "about": "Healthy Beijing students with eyes-closed and eyes-open rest scans.",
        "design": "cross-sectional (one session with 3 rest scans, eyes closed / eyes open); healthy students",
        "ages": "18–30 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI",
          "DWI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No usable SliceTiming: the shared sidecar describes a different protocol",
          "One BOLD file is truncated at the source"
        ],
        "source": {
          "label": "INDI CoRR BNU3",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/bnu_3.html"
        }
      },
      {
        "name": "HNU1",
        "subjects": 30,
        "about": "Healthy adults in Hangzhou scanned 10 times over one month.",
        "design": "test–retest (10 sessions, one every 3 days over one month); healthy adults",
        "ages": "20–30 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "T2w",
          "rest fMRI",
          "DWI",
          "ASL"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR HNU1",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/hnu_1.html"
        },
        "paper": {
          "label": "Chen et al. 2015, PLoS One",
          "url": "https://doi.org/10.1371/journal.pone.0144963"
        }
      },
      {
        "name": "IACAS",
        "subjects": 28,
        "about": "Adults in Beijing (Brainnetome sample) with rest scans about 6 weeks apart.",
        "design": "test–retest (2 rest sessions about 6 weeks apart; a few subjects 3); adults",
        "ages": "19–43 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "SliceTiming in the sidecar is in milliseconds, not seconds",
          "One retest session has no T1w"
        ],
        "source": {
          "label": "INDI CoRR IACAS",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/iacas_1.html"
        }
      },
      {
        "name": "IBATRT",
        "subjects": 22,
        "about": "Adults with resting-state test–retest scans (Virginia Tech).",
        "design": "test–retest (1–2 sessions per subject); adults",
        "ages": "19–48 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "Participants with a retest session have no age in the release",
          "NIfTI header TR (1.755–1.758 s) differs slightly from the sidecar (1.75 s)",
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR IBATRT",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/ibatrt.html"
        }
      },
      {
        "name": "IPCAS1",
        "subjects": 30,
        "about": "Young adults in Beijing scanned twice one week apart.",
        "design": "test–retest (2 sessions one week apart); young adults",
        "ages": "18–24 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI",
          "DWI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR IPCAS1",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/ipcas_1.html"
        },
        "paper": {
          "label": "Zhao et al. 2013, PLoS One",
          "url": "https://doi.org/10.1371/journal.pone.0074096"
        }
      },
      {
        "name": "IPCAS3",
        "subjects": 35,
        "about": "Healthy young adults in Beijing scanned in a conflict-task study.",
        "design": "cross-sectional (one session per experiment, 2 rest scans each; a few subjects in both); healthy young adults",
        "ages": "17–25 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "SliceTiming has twice as many values as slices (and is in milliseconds)",
          "NIfTI header TR is 0 in about a fifth of the runs (sidecar 2.0 s)"
        ],
        "source": {
          "label": "INDI CoRR IPCAS3",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/ipcas_3.html"
        }
      },
      {
        "name": "IPCAS5",
        "subjects": 22,
        "about": "Healthy young men in Beijing rescanned the same day around acute exercise.",
        "design": "test–retest (2 sessions on the same day); healthy young adults",
        "ages": "18–19 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "T1w only in the first session",
          "Sidecar slice-orientation keys do not match the axial images",
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR IPCAS5",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/ipcas_5.html"
        }
      },
      {
        "name": "IPCAS8",
        "subjects": 13,
        "about": "Healthy older adults (Tai Chi study controls) scanned twice a year apart.",
        "design": "longitudinal (2 visits at least 1 year apart); healthy older adults",
        "ages": "50–63 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI",
          "DWI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR IPCAS8",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/ipcas_8.html"
        }
      },
      {
        "name": "JHNU",
        "subjects": 30,
        "about": "Adults aged 20–40 in Nanjing with test–retest rest scans.",
        "design": "test–retest (2 sessions); adults",
        "ages": "20–41 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "T1w only in the first session",
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR JHNU",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/jhnu_1.html"
        }
      },
      {
        "name": "MRN",
        "subjects": 54,
        "about": "Healthy volunteers in Albuquerque scanned twice about four months apart.",
        "design": "test–retest (2 sessions about 4 months apart); healthy volunteers",
        "ages": "10–53 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI",
          "DWI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "Some sessions lack a T1w or a rest scan",
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR MRN",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/mrn_1.html"
        },
        "paper": {
          "label": "Franco et al. 2013, Brain Connectivity",
          "url": "https://doi.org/10.1089/brain.2012.0134"
        }
      },
      {
        "name": "NYU1",
        "subjects": 25,
        "about": "NYU adults with three rest scans: months apart and within one hour.",
        "design": "test–retest (3 rest scans: 2nd 5–11 months after the 1st, 3rd within 45 min of the 2nd); adults",
        "ages": "21–49 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No SliceTiming in the sidecars",
          "The same T1w file is copied into every session"
        ],
        "source": {
          "label": "INDI CoRR NYU1",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/nyu_1.html"
        },
        "paper": {
          "label": "Shehzad et al. 2009, Cerebral Cortex",
          "url": "https://doi.org/10.1093/cercor/bhn256"
        }
      },
      {
        "name": "SWU1",
        "subjects": 20,
        "about": "Chongqing students scanned around attentional-blink training.",
        "design": "test–retest (3 sessions in the release, around a training study); young adults",
        "treatment": "attentional-blink training between scans",
        "ages": "19–24 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "Two T1w per session",
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR SWU1",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/swu_1.html"
        }
      },
      {
        "name": "SWU2",
        "subjects": 27,
        "about": "Chongqing students with two rest scans in an emotional-word experiment.",
        "design": "test–retest (2 rest scans in one experiment); young adults",
        "ages": "18–24 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "T1w only in the first session",
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR SWU2",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/swu_2.html"
        }
      },
      {
        "name": "SWU3",
        "subjects": 23,
        "about": "Chongqing students with two 10-minute rest scans in a Stroop experiment.",
        "design": "test–retest (2 ten-minute rest scans); young adults",
        "ages": "18–25 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "For most subjects the second-session T1w is a copy of the first",
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR SWU3",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/swu_3.html"
        }
      },
      {
        "name": "UM",
        "subjects": 80,
        "about": "Older adults from the Montreal PREVENT-AD sample, scanned twice.",
        "design": "test–retest (2 sessions); older adults",
        "ages": "55–84 y",
        "category": "aging-dementia",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "NIfTI header TR is 0 in about 10% of the runs (sidecar 2.0 s)",
          "SliceTiming in the sidecar is in milliseconds, not seconds",
          "A few sessions have two T1w"
        ],
        "source": {
          "label": "INDI CoRR UM",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/um_1.html"
        }
      },
      {
        "name": "UPSM1",
        "subjects": 100,
        "about": "Pittsburgh children and adolescents rescanned over 1.5 to 4 years.",
        "design": "longitudinal (2–3 visits, 473–1434 days apart); children and adolescents",
        "ages": "10–22 y",
        "category": "development",
        "modalities": [
          "T1w",
          "rest fMRI",
          "DWI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "SliceTiming in the sidecar is in milliseconds, not seconds"
        ],
        "source": {
          "label": "INDI CoRR UPSM1",
          "access": "open",
          "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/upsm_1.html"
        },
        "paper": {
          "label": "Hwang et al. 2013, Cerebral Cortex",
          "url": "https://doi.org/10.1093/cercor/bhs227"
        }
      }
    ],
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "DWI",
      "ASL"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "SliceTiming stored in milliseconds at most sites; missing or mismatched at a few",
      "No field maps and no dataset_description.json in the site releases",
      "NIfTI header TR differs from the sidecar in part of some sites' runs"
    ],
    "source": {
      "label": "INDI CoRR",
      "access": "open",
      "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/"
    },
    "paper": {
      "label": "Zuo et al. 2014, Scientific Data",
      "url": "https://doi.org/10.1038/sdata.2014.49"
    }
  },
  "COAST": {
    "design": "cross-sectional (1 visit); two-site cohort",
    "sites": 2,
    "modalities": [
      "T1w",
      "FLAIR",
      "rest fMRI",
      "DWI"
    ],
    "longitudinal": false,
    "issues": [
      "Some sessions have AP/PA EPI field maps with the same phase-encoding direction, so they cannot be used for distortion correction"
    ],
    "source": {
      "label": "COAST study, collaborator data",
      "access": "application"
    }
  },
  "Dallas": {
    "design": "longitudinal (up to 3 waves, about 4–5 years apart); healthy adults across the lifespan",
    "ages": "21–96 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "FLAIR",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "ASL",
      "PET"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "questionnaires",
      "genetics",
      "biomarkers"
    ],
    "issues": [
      "BOLD sidecars have no SliceTiming (Philips), so slice-timing correction is not possible.",
      "FLAIR images are stored with a T2w suffix (acq-FLAIR_T2w).",
      "Rest run length differs between sessions (154, 180 or 210 volumes, TR 2 s)."
    ],
    "source": {
      "label": "OpenNeuro ds004856",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds004856"
    },
    "paper": {
      "label": "Park et al. 2025, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-025-04847-7"
    }
  },
  "GSP": {
    "design": "cross-sectional (69 rescanned within 6 months); healthy young adults",
    "ages": "18–35 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "questionnaires"
    ],
    "issues": [
      "Ages are released in 2-year bins."
    ],
    "source": {
      "label": "Harvard Dataverse (GSP open access)",
      "access": "registration",
      "url": "https://doi.org/10.7910/DVN/25833"
    },
    "paper": {
      "label": "Holmes et al. 2015, Scientific Data",
      "url": "https://doi.org/10.1038/sdata.2015.31"
    }
  },
  "HABS": {
    "design": "longitudinal (up to 4 MRI visits: 0, 18, 36, 60 months); cognitively normal older adults",
    "ages": "63–93 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "biomarkers"
    ],
    "issues": [
      "Dataset-level BOLD sidecar gives TR 2 s; NIfTI headers and protocol give 3 s",
      "Sidecar SliceTiming is invalid (negative values)",
      "Some visits have rest BOLD but no T1w (about 3% of sessions)"
    ],
    "source": {
      "label": "HABS (MGH)",
      "access": "application",
      "url": "https://habs.mgh.harvard.edu/researchers/"
    },
    "paper": {
      "label": "Dagley et al. 2017, NeuroImage",
      "url": "https://doi.org/10.1016/j.neuroimage.2015.03.069"
    }
  },
  "HCP-A": {
    "design": "longitudinal (up to 4 visits); typically aging adults (HCP-Aging and AABC)",
    "sites": 4,
    "ages": "36–90+ y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "ASL",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "questionnaires"
    ],
    "source": {
      "label": "AABC Release 2 (BALSA / ConnectomeDB)",
      "access": "registration",
      "url": "https://balsa.wustl.edu/project?project=AABC2"
    },
    "paper": {
      "label": "Bookheimer et al. 2019, NeuroImage",
      "url": "https://doi.org/10.1016/j.neuroimage.2018.10.009"
    }
  },
  "HCP-YA": {
    "design": "cross-sectional (45 retest); healthy young adult twins and their siblings",
    "ages": "22–35 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps",
      "MEG"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "questionnaires",
      "genetics"
    ],
    "issues": [
      "The raw S1200 NIfTI files have no JSON sidecars: TR, phase encoding and timing come from the HCP protocol documents.",
      "Families of twins and siblings: subjects are not independent; exact age and family structure are restricted data."
    ],
    "source": {
      "label": "ConnectomeDB (HCP Young Adult S1200)",
      "access": "registration",
      "url": "https://www.humanconnectome.org/study/hcp-young-adult"
    },
    "paper": {
      "label": "Van Essen et al. 2013, NeuroImage",
      "url": "https://doi.org/10.1016/j.neuroimage.2013.05.041"
    }
  },
  "HBCD": {
    "design": "longitudinal (from pregnancy through early childhood); U.S. infants and their families",
    "sites": 27,
    "ages": "1–16 months",
    "category": "development",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "cognition",
      "questionnaires"
    ],
    "source": {
      "label": "NBDC Data Hub",
      "access": "application",
      "url": "https://www.nbdc-datahub.org/hbcd-study"
    },
    "paper": {
      "label": "Volkow et al. 2024, Developmental Cognitive Neuroscience",
      "url": "https://doi.org/10.1016/j.dcn.2024.101423"
    }
  },
  "HRV-ER": {
    "design": "longitudinal (2 visits, before and after 5 weeks of HRV biofeedback); healthy younger and older adults",
    "treatment": "5 weeks of daily heart rate variability biofeedback (randomized to raise or lower heart-rate oscillations)",
    "ages": "18–78 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "ASL"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "cognition",
      "questionnaires",
      "biomarkers"
    ],
    "issues": [
      "Multi-echo resting-state BOLD (3 echoes); no field maps.",
      "Ages released as bins for older adults.",
      "A partial-coverage locus coeruleus T1w slab (acq-lc) sits next to the whole-brain T1w."
    ],
    "source": {
      "label": "OpenNeuro ds003823",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds003823"
    },
    "paper": {
      "label": "Yoo et al. 2023, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-023-02396-5"
    }
  },
  "LEMON": {
    "design": "cross-sectional (two protocols, LEMON and Neuroanatomy & Connectivity); healthy young and older adults",
    "ages": "20–80 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "rest fMRI",
      "DWI",
      "field maps",
      "EEG"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "questionnaires",
      "clinical scales"
    ],
    "issues": [
      "Ages are released in 5-year bins.",
      "The T1w is the MP2RAGE UNI image with strong background noise outside the head.",
      "Resting-state echo time differs between protocols (39.4 ms N&C vs 30 ms LEMON)."
    ],
    "source": {
      "label": "OpenNeuro ds000221",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds000221"
    },
    "paper": {
      "label": "Babayan et al. 2019, Scientific Data",
      "url": "https://doi.org/10.1038/sdata.2018.308"
    }
  },
  "MICA-MICs": {
    "design": "cross-sectional; healthy adults",
    "ages": "15–45 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": false,
    "issues": [
      "Spin-echo field maps are stored in func/ with a bold suffix (acq-APse / acq-PAse)."
    ],
    "source": {
      "label": "CONP / OSF (MICA-MICs)",
      "access": "open",
      "url": "https://osf.io/j532r/"
    },
    "paper": {
      "label": "Royer et al. 2022, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-022-01682-y"
    }
  },
  "MIDUS": {
    "design": "longitudinal (core sample, 2 waves about 10 years apart) plus a cross-sectional Refresher sample; U.S. adults in midlife and older age",
    "ages": "26–95 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "ASL",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "Rest fMRI only in MIDUS 3 and Refresher; MIDUS 2 BOLD runs are task fMRI.",
      "MIDUS 3 rest sidecars give the wrong phase-encoding sign (distortion correction worse than none).",
      "Refresher field maps have no magnitude image, so they cannot be used for distortion correction."
    ],
    "source": {
      "label": "MIDUS Neuroscience Repository",
      "access": "application",
      "url": "https://midus.wisc.edu/midus-neuroscience-repository/"
    }
  },
  "NACC": {
    "design": "longitudinal (up to 4 MRI sessions, most scanned once); participants of U.S. Alzheimer's Disease Research Centers (SCAN and CLARiTI MRI)",
    "groups": "cognitively normal, MCI, other impairment and dementia",
    "ages": "33–97 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "rest fMRI",
      "PET"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales",
      "genetics",
      "biomarkers"
    ],
    "issues": [
      "Rest BOLD protocols differ by center and scanner (multiband TR 0.6–0.8 s; GE TR 1.5–3 s)",
      "About 11% of rest runs have no usable SliceTiming",
      "Some recent scans have no age or diagnosis until a newer UDS freeze (about 9%)"
    ],
    "source": {
      "label": "NACC (SCAN imaging via LONI IDA)",
      "access": "application",
      "url": "https://naccdata.org/requesting-data/data-request-process"
    },
    "paper": {
      "label": "Beekly et al. 2007, Alzheimer Dis Assoc Disord",
      "url": "https://doi.org/10.1097/WAD.0b013e318142774e"
    }
  },
  "NAPLS3": {
    "design": "longitudinal (up to 6 visits); youth at clinical high risk for psychosis and controls",
    "sites": 9,
    "groups": "clinical high risk for psychosis (converters and non-converters) and healthy controls",
    "ages": "12–31 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps",
      "EEG"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales",
      "questionnaires",
      "handedness",
      "biomarkers"
    ],
    "issues": [
      "GE sites have no SliceTiming, and field maps at two GE sites are unusable",
      "One GE site stores field maps in Hz without phase unwrapping (values wrap around)",
      "Some Siemens single-band rest runs use TR 2.81 s instead of 2.5 s"
    ],
    "source": {
      "label": "NDA collection 2275",
      "access": "application",
      "url": "https://nda.nih.gov/edit_collection.html?id=2275"
    },
    "paper": {
      "label": "Addington et al. 2022, Schizophrenia Research",
      "url": "https://doi.org/10.1016/j.schres.2020.04.010"
    }
  },
  "NEBULA101": {
    "design": "cross-sectional; healthy multilingual adults (Geneva)",
    "ages": "18–39 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "cognition"
    ],
    "source": {
      "label": "OpenNeuro ds005613",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds005613"
    },
    "paper": {
      "label": "Rampinini et al. 2025, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-024-04357-y"
    }
  },
  "NIMH Healthy": {
    "design": "cross-sectional; healthy adult research volunteers at the NIMH (a few have a second visit)",
    "ages": "18–72 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "rest fMRI",
      "DWI",
      "ASL",
      "MEG"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "cognition",
      "clinical scales",
      "questionnaires",
      "biomarkers"
    ],
    "issues": [
      "Multi-echo resting-state BOLD (4 echoes) with reverse phase-encoding runs.",
      "About 12% of MRI participants have no resting-state BOLD.",
      "T1w given both raw and intensity-corrected (rec-SCIC); one raw BOLD file is truncated in release 2.1.0."
    ],
    "source": {
      "label": "OpenNeuro ds005752",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds005752"
    },
    "paper": {
      "label": "Nugent et al. 2022, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-022-01623-9"
    }
  },
  "NKI-RS": {
    "design": "longitudinal (baseline and follow-up visits); community lifespan sample from Rockland County, NY",
    "ages": "6–85 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "ASL"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "handedness"
    ],
    "issues": [
      "Rest fMRI acquired three ways per visit (multiband TR 0.645 s and 1.4 s, standard TR 2.5 s).",
      "pCASL perfusion runs are stored in func/ as task-pCASL BOLD files.",
      "Some visits have no T1w."
    ],
    "source": {
      "label": "INDI (fcp-indi, NKI-RS)",
      "access": "open",
      "url": "https://fcon_1000.projects.nitrc.org/indi/enhanced/"
    },
    "paper": {
      "label": "Nooner et al. 2012, Frontiers in Neuroscience",
      "url": "https://doi.org/10.3389/fnins.2012.00152"
    }
  },
  "NTB infant": {
    "design": "longitudinal (up to 7 visits); awake infants and toddlers in cognitive fMRI tasks (Turk-Browne lab, 7 releases)",
    "ages": "4–33 months",
    "category": "development",
    "modalities": [
      "T1w",
      "task fMRI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "No field maps and no slice-timing information.",
      "TR stored inconsistently in headers (2.0 vs 2000).",
      "Anatomicals are PETRA scans; one release has only brain-masked anatomicals."
    ],
    "source": {
      "label": "Dryad (Turk-Browne lab infant fMRI releases)",
      "access": "open",
      "url": "https://datadryad.org/dataset/doi:10.5061/dryad.8gtht76k3"
    },
    "paper": {
      "label": "Ellis et al. 2020, Nature Communications",
      "url": "https://doi.org/10.1038/s41467-020-18286-y"
    }
  },
  "NYU CUD": {
    "design": "cross-sectional; adults with cocaine dependence, abstinent for more than 2 weeks",
    "groups": "cocaine dependence and controls (controls released only as derived images)",
    "ages": "20–51 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "handedness"
    ],
    "issues": [
      "T1w available only skull-stripped and in MNI space (raw T1w not public).",
      "No field maps.",
      "Do not combine with FCON1000 NewYork_a: control participants overlap."
    ],
    "source": {
      "label": "INDI / NITRC (1000 FCP retro: NYU_Cocaine)",
      "access": "registration",
      "url": "http://fcon_1000.projects.nitrc.org/indi/retro/nyuCocaine.html"
    },
    "paper": {
      "label": "Kelly et al. 2011, Biological Psychiatry",
      "url": "https://doi.org/10.1016/j.biopsych.2010.11.022"
    }
  },
  "OASIS3": {
    "design": "longitudinal (up to 10 MRI sessions); cognitively normal adults and people at various stages of cognitive decline",
    "groups": "cognitively normal, and cognitive decline including Alzheimer's dementia",
    "ages": "42–95 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "ASL",
      "rest fMRI",
      "DWI",
      "PET"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales",
      "genetics",
      "biomarkers"
    ],
    "issues": [
      "Rest protocols changed over the years (TR 2.2 s classic to multiband TR 0.5–0.8 s)",
      "No field maps; about 30% of rest scans lack SliceTiming",
      "Oldest 1.5 T T1w scans have no orientation in the header"
    ],
    "source": {
      "label": "OASIS-3 (NITRC-IR)",
      "access": "application",
      "url": "https://sites.wustl.edu/oasisbrains/home/oasis-3/"
    },
    "paper": {
      "label": "LaMontagne et al. 2019, medRxiv",
      "url": "https://doi.org/10.1101/2019.12.13.19014902"
    }
  },
  "ON-Harmony": {
    "design": "test–retest (travelling heads, 165 sessions); healthy adults each scanned on 6 3T scanners, about half with within-scanner repeats",
    "sites": 5,
    "ages": "19–50 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "Sessions are scanners, not time points; one age per participant and no scan dates.",
      "Several resting-state variants (multiband, resolution) per session."
    ],
    "source": {
      "label": "OpenNeuro ds004712",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds004712"
    },
    "paper": {
      "label": "Warrington et al. 2025, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-025-04822-2"
    }
  },
  "OpenNeuro": {
    "design": "collection of 13 independent OpenNeuro studies; healthy children, adults and older adults, plus depression, Parkinson's disease and epilepsy samples",
    "parts": [
      {
        "name": "Bilingualism",
        "subjects": 64,
        "id": "ds001796",
        "about": "Adult bilinguals with varied second-language experience.",
        "design": "cross-sectional; healthy bilingual adults",
        "ages": "18–52 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "DWI",
          "rest fMRI",
          "field maps"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "handedness",
          "questionnaires"
        ],
        "issues": [
          "Field maps are present but not linked to the BOLD runs (no IntendedFor)",
          "Two T1w per subject: original and intensity-normalized (rec-NORM)",
          "Reverse phase-encoded DWI scans sit in a bidsignore folder"
        ],
        "source": {
          "label": "OpenNeuro ds001796",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds001796"
        },
        "paper": {
          "label": "DeLuca et al. 2019, PNAS",
          "url": "https://doi.org/10.1073/pnas.1811513116"
        }
      },
      {
        "name": "Creativity",
        "subjects": 65,
        "id": "ds002330",
        "about": "Healthy adults assessed on creativity tests.",
        "design": "cross-sectional; healthy adults",
        "ages": "20–35 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "T2w",
          "DWI",
          "rest fMRI",
          "field maps"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "cognition",
          "questionnaires"
        ],
        "issues": [
          "Two rest runs per subject; spin-echo field maps not linked to BOLD (no IntendedFor)",
          "One rest run is truncated (15 volumes)"
        ],
        "source": {
          "label": "OpenNeuro ds002330",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds002330"
        },
        "paper": {
          "label": "Sunavsky & Poppenk 2020, NeuroImage",
          "url": "https://doi.org/10.1016/j.neuroimage.2019.116292"
        }
      },
      {
        "name": "Depression-EC",
        "subjects": 72,
        "id": "ds002748",
        "about": "Adults with mild depression and healthy controls, eyes-closed rest.",
        "design": "cross-sectional; adults with depression and healthy controls",
        "ages": "19–55 y",
        "category": "psychiatric",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "diagnosis",
          "cognition",
          "clinical scales",
          "questionnaires"
        ],
        "issues": [
          "Partial field of view (25 slices): inferior brain and cerebellum partly missing",
          "Eyes-closed rest, 100 volumes (TR 2.5 s)",
          "No field maps"
        ],
        "source": {
          "label": "OpenNeuro ds002748",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds002748"
        },
        "paper": {
          "label": "Bezmaternykh et al. 2021, Neural Plasticity",
          "url": "https://doi.org/10.1155/2021/8846097"
        }
      },
      {
        "name": "FoodBrain",
        "subjects": 83,
        "id": "ds004697",
        "about": "Children aged 7–8 at enrollment, scanned with food-cue fMRI.",
        "design": "cross-sectional (1 MRI visit within a 1-year study); healthy-weight children",
        "ages": "7–8 y",
        "category": "development",
        "modalities": [
          "T1w",
          "rest fMRI",
          "task fMRI",
          "field maps"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "During the rest scan children watched an abstract video",
          "T1w defaced with pydeface",
          "A few subjects have no rest BOLD"
        ],
        "source": {
          "label": "OpenNeuro ds004697",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds004697"
        },
        "paper": {
          "label": "Fuchs et al. 2024, Appetite",
          "url": "https://doi.org/10.1016/j.appet.2024.107289"
        }
      },
      {
        "name": "LPP-HK",
        "subjects": 50,
        "id": "ds004718",
        "about": "Healthy older Cantonese speakers listening to The Little Prince.",
        "design": "cross-sectional; healthy right-handed older adults",
        "ages": "65–77 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI",
          "task fMRI",
          "EEG"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "cognition",
          "questionnaires"
        ],
        "issues": [
          "BOLD sidecars have no SliceTiming",
          "2 of 52 participants have EEG only (no MRI)"
        ],
        "source": {
          "label": "OpenNeuro ds004718",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds004718"
        },
        "paper": {
          "label": "Momenian et al. 2024, Scientific Data",
          "url": "https://doi.org/10.1038/s41597-024-03745-8"
        }
      },
      {
        "name": "MonoBilingual",
        "subjects": 92,
        "id": "ds001747",
        "about": "Young adult monolinguals and early and late bilinguals.",
        "design": "cross-sectional; healthy young adults (monolingual, early and late bilingual)",
        "ages": "18–29 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "questionnaires"
        ],
        "issues": [
          "Multiband rest fMRI (TR 0.875 s, 823 volumes)",
          "No field maps"
        ],
        "source": {
          "label": "OpenNeuro ds001747",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds001747"
        }
      },
      {
        "name": "PD-FCcog",
        "subjects": 58,
        "id": "ds004392",
        "about": "People with Parkinson's disease across the range of cognitive impairment.",
        "design": "cross-sectional; people with Parkinson's disease",
        "groups": "Parkinson's disease with normal cognition, MCI or dementia",
        "ages": "55–89 y",
        "category": "neurological",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "handedness"
        ],
        "issues": [
          "BOLD sidecars have no SliceTiming",
          "No field maps"
        ],
        "source": {
          "label": "OpenNeuro ds004392",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds004392"
        },
        "paper": {
          "label": "Wylie et al. 2023, European Journal of Neuroscience",
          "url": "https://doi.org/10.1111/ejn.15899"
        }
      },
      {
        "name": "SMN4Lang",
        "subjects": 12,
        "id": "ds004078",
        "about": "Healthy Mandarin-speaking adults listening to 6 hours of stories.",
        "design": "cross-sectional (separate fMRI and MEG visits); healthy right-handed adults",
        "ages": "23–30 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "T2w",
          "DWI",
          "rest fMRI",
          "task fMRI",
          "MEG"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "handedness"
        ],
        "issues": [
          "Two T1w and two T2w runs per subject",
          "No field maps"
        ],
        "source": {
          "label": "OpenNeuro ds004078",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds004078"
        },
        "paper": {
          "label": "Wang et al. 2022, Scientific Data",
          "url": "https://doi.org/10.1038/s41597-022-01708-5"
        }
      },
      {
        "name": "SpeechDisfluency",
        "subjects": 81,
        "id": "ds003469",
        "about": "Healthy young adults scanned at rest.",
        "design": "cross-sectional; healthy adults",
        "ages": "18–39 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI",
          "field maps"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "source": {
          "label": "OpenNeuro ds003469",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds003469"
        }
      },
      {
        "name": "SympathovagalFC",
        "subjects": 88,
        "id": "ds004648",
        "about": "Healthy young Colombian men with heart-rate and gut-microbiota data.",
        "design": "cross-sectional; healthy men",
        "ages": "21–40 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "biomarkers"
        ],
        "issues": [
          "Men only",
          "BOLD sidecars have no SliceTiming",
          "No field maps"
        ],
        "source": {
          "label": "OpenNeuro ds004648",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds004648"
        },
        "paper": {
          "label": "Miranda-Angulo et al. 2024, Psychoneuroendocrinology",
          "url": "https://doi.org/10.1016/j.psyneuen.2024.107003"
        }
      },
      {
        "name": "TLE-UNAM",
        "subjects": 66,
        "id": "ds004469",
        "about": "People with temporal lobe epilepsy and healthy controls in Mexico.",
        "design": "cross-sectional; temporal lobe epilepsy patients and healthy controls",
        "groups": "temporal lobe epilepsy and healthy controls",
        "ages": "17–57 y",
        "category": "neurological",
        "modalities": [
          "T1w",
          "rest fMRI",
          "task fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "diagnosis",
          "cognition"
        ],
        "issues": [
          "Rest task is labelled 'resting'; working-memory task (Sternberg)",
          "No field maps",
          "One subject has no rest scan"
        ],
        "source": {
          "label": "OpenNeuro ds004469",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds004469"
        },
        "paper": {
          "label": "Fajardo-Valdez et al. 2024, PLoS One",
          "url": "https://doi.org/10.1371/journal.pone.0295142"
        }
      },
      {
        "name": "rsfMRI-EEG-NF",
        "subjects": 42,
        "id": "ds001408",
        "about": "Healthy adults scanned before and after one EEG neurofeedback session.",
        "design": "longitudinal (2 sessions, before and after real or sham neurofeedback, same day); healthy right-handed adults",
        "treatment": "one session of real or sham EEG neurofeedback between the two scans",
        "ages": "18–44 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "Age is missing for about 20% of participants",
          "BOLD sidecars have no SliceTiming",
          "No field maps"
        ],
        "source": {
          "label": "OpenNeuro ds001408",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds001408"
        },
        "paper": {
          "label": "Dobrushina et al. 2020, Frontiers in Human Neuroscience",
          "url": "https://doi.org/10.3389/fnhum.2020.00192"
        }
      },
      {
        "name": "rtfMRI-NF",
        "subjects": 70,
        "id": "ds003831",
        "about": "Healthy adults in a real-time fMRI affect-regulation study.",
        "design": "cross-sectional; healthy adults without psychiatric disorder",
        "ages": "18–64 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI",
          "task fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "A few subjects have no T1w",
          "Physiological recordings (respiration, facial EMG) for some runs",
          "No field maps"
        ],
        "source": {
          "label": "OpenNeuro ds003831",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds003831"
        }
      },
      {
        "longitudinal": false,
        "name": "BackgroundConn",
        "subjects": 49,
        "id": "ds004349",
        "about": "Young adults with a rest scan before a passive face-viewing task.",
        "design": "cross-sectional (1 MRI session); healthy young adults",
        "ages": "18–28 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "T2w",
          "rest fMRI",
          "task fMRI"
        ],
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "The authors marked 6 participants as excluded (sleep, non-compliance, too little rest data)",
          "Two subjects have truncated image files at the source"
        ],
        "source": {
          "label": "OpenNeuro ds004349",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds004349"
        },
        "paper": {
          "label": "Frank & Zeithamova 2023, Brain and Behavior",
          "url": "https://doi.org/10.1002/brb3.3015"
        },
        "added": "2026-12-10"
      },
      {
        "longitudinal": false,
        "name": "ChronicPainPlacebo",
        "subjects": 76,
        "id": "ds000208",
        "about": "Knee osteoarthritis pain patients before placebo trials, and controls.",
        "design": "cross-sectional (pretreatment scans from two placebo trials); 56 knee osteoarthritis patients and 20 healthy controls",
        "groups": "knee osteoarthritis chronic pain; healthy controls",
        "treatment": "pretreatment scans of placebo pill trials",
        "ages": "44–78 y",
        "category": "clinical-other",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "phenotypes": [
          "age",
          "sex",
          "diagnosis"
        ],
        "issues": [
          "No JSON sidecars at the source (TR and timing only in the NIfTI header)"
        ],
        "source": {
          "label": "OpenNeuro ds000208",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds000208"
        },
        "paper": {
          "label": "Tétreault et al. 2016, PLoS Biology",
          "url": "https://doi.org/10.1371/journal.pbio.1002570"
        },
        "added": "2026-12-10"
      },
      {
        "longitudinal": false,
        "name": "CPRO",
        "subjects": 96,
        "id": "ds003701",
        "about": "Healthy young adults with rest and rule-learning task fMRI.",
        "design": "cross-sectional (1 MRI session); healthy young adults",
        "ages": "18–38 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "T2w",
          "rest fMRI",
          "task fMRI",
          "field maps"
        ],
        "phenotypes": [
          "age",
          "sex"
        ],
        "source": {
          "label": "OpenNeuro ds003701",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds003701"
        },
        "paper": {
          "label": "Ito et al. 2017, Nature Communications",
          "url": "https://doi.org/10.1038/s41467-017-01000-w"
        },
        "added": "2026-12-10"
      },
      {
        "longitudinal": false,
        "name": "MagicCuriosity",
        "subjects": 50,
        "id": "ds004182",
        "about": "Healthy adults watching magic tricks, with rest scans before and after.",
        "design": "cross-sectional (1 MRI session, memory test a week later); healthy adults",
        "ages": "18–37 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI",
          "task fMRI",
          "field maps"
        ],
        "phenotypes": [
          "age",
          "sex",
          "cognition"
        ],
        "issues": [
          "Field maps have no IntendedFor at the source"
        ],
        "source": {
          "label": "OpenNeuro ds004182",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds004182"
        },
        "paper": {
          "label": "Meliss et al. 2024, Scientific Data",
          "url": "https://doi.org/10.1038/s41597-024-03675-5"
        },
        "added": "2026-12-10"
      },
      {
        "name": "FoodChoice",
        "subjects": 80,
        "id": "ds002643",
        "about": "Adults rating and choosing foods in a self-control replication study.",
        "design": "cross-sectional (1 MRI visit); healthy adults; preregistered replication of a food-choice self-control fMRI study",
        "ages": "18–43 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI",
          "task fMRI",
          "field maps"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "source": {
          "label": "OpenNeuro ds002643",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds002643"
        },
        "paper": {
          "label": "Scholz et al. 2022, Human Brain Mapping",
          "url": "https://doi.org/10.1002/hbm.26065"
        },
        "added": "2026-12-12"
      },
      {
        "name": "PsiConnect",
        "subjects": 65,
        "id": "ds006110",
        "about": "Healthy adults scanned before and during a single psilocybin dose.",
        "design": "longitudinal (2 MRI visits: baseline, then acute psilocybin about a week later); healthy adults; multi-echo BOLD with rest, meditation, music and movie conditions",
        "ages": "19–54 y",
        "category": "healthy-lifespan",
        "treatment": "single 19 mg psilocybin dose at the second visit; half of the cohort finished an 8-week mindfulness course before baseline",
        "modalities": [
          "T1w",
          "T2w",
          "rest fMRI",
          "task fMRI",
          "field maps",
          "EEG"
        ],
        "longitudinal": true,
        "phenotypes": [
          "age",
          "questionnaires"
        ],
        "issues": [
          "sex and other demographics are withheld in the public release",
          "8 second-visit T1w were excluded by the authors after QC",
          "field maps carry no IntendedFor / B0FieldIdentifier in the release"
        ],
        "source": {
          "label": "OpenNeuro ds006110",
          "access": "open",
          "url": "https://openneuro.org/datasets/ds006110"
        },
        "paper": {
          "label": "Novelli et al. 2026, Scientific Data",
          "url": "https://doi.org/10.1038/s41597-026-07312-1"
        },
        "added": "2026-12-27"
      }
    ],
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age"
    ],
    "source": {
      "label": "OpenNeuro (13 datasets)",
      "access": "open",
      "url": "https://openneuro.org"
    },
    "paper": {
      "label": "Markiewicz et al. 2021, eLife",
      "url": "https://doi.org/10.7554/eLife.71774"
    }
  },
  "Oregon ADHD1000": {
    "design": "longitudinal (annual follow-up, up to 6 MRI visits); children and adolescents with and without ADHD",
    "groups": "ADHD, subthreshold ADHD and controls",
    "ages": "7–21 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "DWI",
      "field maps",
      "EEG"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales",
      "questionnaires",
      "handedness",
      "genetics"
    ],
    "issues": [
      "Scanner and protocol change mid-study: Siemens Trio single-band (TR 2.5 s) until 2016, then Prisma multiband (TR 0.8 s)",
      "SliceTiming is broken in many Prisma multiband sidecars (values wrap to ~86400 s)",
      "Field maps exist only for multiband runs, and raw IntendedFor is mostly empty"
    ],
    "source": {
      "label": "NDA collection 2857",
      "access": "application",
      "url": "https://nda.nih.gov/edit_collection.html?id=2857"
    },
    "paper": {
      "label": "Nigg et al. 2023, Developmental Cognitive Neuroscience",
      "url": "https://doi.org/10.1016/j.dcn.2023.101222"
    }
  },
  "PAN": {
    "design": "longitudinal (baseline at all sites; 2-year follow-up MRI at one site); healthy older adults",
    "sites": 4,
    "ages": "50–79 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "rest fMRI",
      "DWI",
      "ASL",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "cognition",
      "biomarkers",
      "questionnaires"
    ],
    "issues": [
      "Releases before 3.0.0 had wrong PhaseEncodingDirection in the Baltimore (Philips) field maps and DWI.",
      "Follow-up MRI only at the Tucson site.",
      "participants.tsv age is an estimate at baseline; scan dates are shifted by 1–15 days."
    ],
    "source": {
      "label": "OpenNeuro ds007522",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds007522"
    }
  },
  "PEARL-Neuro": {
    "design": "cross-sectional; healthy middle-aged adults genotyped for APOE and PICALM Alzheimer's risk variants",
    "ages": "50–63 y",
    "category": "aging-dementia",
    "modalities": [
      "rest fMRI",
      "task fMRI",
      "EEG"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "genetics",
      "cognition",
      "questionnaires"
    ],
    "issues": [
      "Public release has no T1w; T1w only on request under a data use agreement"
    ],
    "source": {
      "label": "OpenNeuro ds004796",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds004796"
    },
    "paper": {
      "label": "Dzianok & Kublik 2024, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-024-03106-5"
    }
  },
  "PING": {
    "design": "cross-sectional; typically developing children and adolescents",
    "sites": 10,
    "ages": "3–20 y",
    "category": "development",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "questionnaires",
      "genetics"
    ],
    "issues": [
      "GE rest scans alternate the phase-encoding polarity between volumes",
      "Three scanner vendors (Siemens, Philips, GE)",
      "A few participants.tsv ages are implausible (under 1 year)"
    ],
    "source": {
      "label": "NDA collection 2607",
      "access": "application",
      "url": "https://nda.nih.gov/edit_collection.html?id=2607"
    },
    "paper": {
      "label": "Jernigan et al. 2016, NeuroImage",
      "url": "https://doi.org/10.1016/j.neuroimage.2015.04.057"
    }
  },
  "Pointer": {
    "design": "longitudinal (2-year lifestyle trial with baseline and follow-up imaging); older adults at risk of cognitive decline",
    "treatment": "2-year multidomain lifestyle intervention (structured vs self-guided)",
    "sites": 5,
    "ages": "60–79 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI",
      "PET"
    ],
    "longitudinal": true,
    "paper": {
      "label": "Harrison et al. 2026, JAMA Neurology",
      "url": "https://doi.org/10.1001/jamaneurol.2026.0832"
    }
  },
  "PPMI": {
    "design": "longitudinal (up to 4 MRI visits in this release); international multi-center study of early Parkinson's disease",
    "groups": "Parkinson's disease, prodromal, SWEDD and healthy controls",
    "ages": "30–88 y",
    "category": "neurological",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "clinical scales",
      "genetics",
      "biomarkers"
    ],
    "issues": [
      "Four MRI vendors (Siemens, GE, Philips, Toshiba) with different rest protocols",
      "About 18% of rest runs lack SliceTiming",
      "Field maps in about two thirds of sessions"
    ],
    "source": {
      "label": "LONI IDA (PPMI)",
      "access": "application",
      "url": "https://www.ppmi-info.org/access-data-specimens/download-data"
    },
    "paper": {
      "label": "Marek et al. 2018, Annals of Clinical and Translational Neurology",
      "url": "https://doi.org/10.1002/acn3.644"
    }
  },
  "PREVENT-AD": {
    "design": "longitudinal (up to 7 visits over up to 5 years); cognitively unimpaired older adults with a parental or multiple-sibling history of Alzheimer's",
    "ages": "55–88 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "rest fMRI",
      "task fMRI",
      "ASL",
      "DWI",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "cognition",
      "clinical scales",
      "genetics",
      "biomarkers",
      "questionnaires"
    ],
    "issues": [
      "About a quarter of sessions have 2–3 repeated T1w scans; a few include scanner-reformatted T1w copies",
      "Most non-imaging data are in the registered (application) release"
    ],
    "source": {
      "label": "Open PREVENT-AD (LORIS)",
      "access": "open",
      "url": "https://openpreventad.loris.ca"
    },
    "paper": {
      "label": "Tremblay-Mercier et al. 2021, NeuroImage: Clinical",
      "url": "https://doi.org/10.1016/j.nicl.2021.102733"
    }
  },
  "PennLEAD": {
    "design": "longitudinal (up to 3 visits); youth aged 8–16 at enrollment, typically developing, ADHD or psychosis spectrum",
    "groups": "psychosis spectrum, ADHD and typically developing",
    "ages": "8–20 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps",
      "ASL"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales",
      "questionnaires"
    ],
    "issues": [
      "One resting run was recorded while a movie was accidentally playing (labelled task-restfilm).",
      "A few sessions have fMRI field-map pairs with the same phase-encoding direction."
    ],
    "source": {
      "label": "OpenNeuro ds007116",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds007116"
    },
    "paper": {
      "label": "Sevchik et al. 2025, bioRxiv (preprint)",
      "url": "https://doi.org/10.1101/2025.11.10.687633"
    }
  },
  "QTAB": {
    "design": "longitudinal (2 visits); adolescent twins and triplets",
    "ages": "9–16 y",
    "category": "development",
    "modalities": [
      "T1w",
      "T2w",
      "FLAIR",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "ASL",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "cognition",
      "questionnaires"
    ],
    "issues": [
      "Twin sample: members of a family are not independent (family_id); zygosity is restricted.",
      "Ages in participants.tsv are whole years.",
      "The dataset field maps cover only the session-2 task runs; rest runs come as an AP/PA pair."
    ],
    "source": {
      "label": "OpenNeuro ds004146",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds004146"
    },
    "paper": {
      "label": "Strike et al. 2023, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-023-02038-w"
    }
  },
  "RBC-CCNP": {
    "design": "cross-sectional (one visit in the RBC release); children and adolescents in China",
    "ages": "6–17 y",
    "category": "development",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "clinical scales"
    ],
    "source": {
      "label": "RBC (INDI)",
      "access": "open",
      "url": "https://reprobrainchart.github.io/"
    },
    "paper": {
      "label": "Liu et al. 2021, Developmental Cognitive Neuroscience",
      "url": "https://doi.org/10.1016/j.dcn.2021.101020"
    }
  },
  "RBC-PNC": {
    "design": "cross-sectional (one visit in the RBC release); Philadelphia youth",
    "ages": "8–23 y",
    "category": "development",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "field maps"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "clinical scales"
    ],
    "issues": [
      "T1w images are refaced by RBC",
      "About 11% of sessions have T1w only (no rest BOLD)",
      "Rest BOLD is single-band (TR 3 s, 124 volumes; 100 in some sessions)"
    ],
    "source": {
      "label": "RBC (INDI)",
      "access": "open",
      "url": "https://reprobrainchart.github.io/"
    },
    "paper": {
      "label": "Satterthwaite et al. 2014, NeuroImage",
      "url": "https://doi.org/10.1016/j.neuroimage.2013.07.064"
    }
  },
  "SALD": {
    "design": "cross-sectional; healthy adults across the adult lifespan",
    "ages": "19–80 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "handedness"
    ],
    "issues": [
      "No field maps."
    ],
    "source": {
      "label": "INDI (fcp-indi, SALD)",
      "access": "open",
      "url": "http://fcon_1000.projects.nitrc.org/indi/retro/sald.html"
    },
    "paper": {
      "label": "Wei et al. 2018, Scientific Data",
      "url": "https://doi.org/10.1038/sdata.2018.134"
    }
  },
  "CoRR SWU4": {
    "overlap": "The same people as SLIM (its first two visits); shown here, counted only in SLIM.",
    "design": "test–retest (2 sessions one year apart); college students",
    "ages": "17–28 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "A few sessions have no age or sex in the release."
    ],
    "source": {
      "label": "INDI CoRR SWU4",
      "access": "open",
      "url": "http://fcon_1000.projects.nitrc.org/indi/CoRR/html/swu_4.html"
    }
  },
  "SLIM": {
    "overlap": "Its first two visits are also released as CoRR SWU4 (the same people); counted here only.",
    "design": "longitudinal (up to 3 visits within 3.5 years); healthy young adults",
    "ages": "17–28 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "questionnaires"
    ],
    "issues": [
      "About half of the BOLD NIfTI headers give TR 1.0 s; the true TR is 2.0 s.",
      "No BIDS sidecars or SliceTiming in the release.",
      "A few T1w files (about 1% of sessions) are truncated at the source."
    ],
    "source": {
      "label": "INDI (fcp-indi, SLIM)",
      "access": "open",
      "url": "http://fcon_1000.projects.nitrc.org/indi/retro/southwestuni_qiu_index.html"
    },
    "paper": {
      "label": "Liu et al. 2017, Scientific Data",
      "url": "https://doi.org/10.1038/sdata.2017.17"
    }
  },
  "SUDMEX-CONN": {
    "design": "cross-sectional; adults with cocaine use disorder and healthy controls (Mexico)",
    "groups": "cocaine use disorder and healthy controls",
    "ages": "18–50 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "handedness",
      "clinical scales"
    ],
    "issues": [
      "A few participants have no BOLD field map (or one meant only for DWI).",
      "Group label missing for about 5% of participants.tsv rows."
    ],
    "source": {
      "label": "OpenNeuro ds003346",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds003346"
    },
    "paper": {
      "label": "Angeles-Valdez et al. 2022, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-022-01251-3"
    }
  },
  "SUD Mexico rTMS": {
    "design": "longitudinal (up to 6 time points, baseline to 12 months); randomized sham-controlled 5-Hz rTMS trial in Mexico City",
    "groups": "Cocaine use disorder patients (active and sham rTMS)",
    "treatment": "5-Hz rTMS vs sham rTMS",
    "ages": "18–48 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "clinical scales",
      "cognition"
    ],
    "issues": [
      "Two later-visit sessions are byte-identical copies of an earlier visit",
      "Several EPI field maps per session (some meant for DWI); IntendedFor links need checking",
      "Scan dates are not in the BIDS files; visit timing comes from the Zenodo clinical table"
    ],
    "source": {
      "label": "OpenNeuro ds003037",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds003037"
    },
    "paper": {
      "label": "Garza-Villarreal et al. 2021, Biol Psychiatry CNNI",
      "url": "https://doi.org/10.1016/j.bpsc.2021.01.003"
    }
  },
  "TCP": {
    "design": "cross-sectional; adults with a broad range of psychiatric illnesses and a healthy comparison group",
    "sites": 2,
    "groups": "Psychiatric patients (transdiagnostic) and healthy comparison group",
    "ages": "18–70 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "field maps"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "questionnaires",
      "clinical scales"
    ],
    "issues": [
      "BOLD sidecars are not linked to the spin-echo field maps (no IntendedFor / B0FieldSource)"
    ],
    "source": {
      "label": "OpenNeuro ds005237",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds005237"
    },
    "paper": {
      "label": "Chopra et al. 2025, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-025-04895-z"
    }
  },
  "UCLA CNP": {
    "design": "cross-sectional; UCLA Consortium for Neuropsychiatric Phenomics LA5c adults",
    "groups": "Schizophrenia, bipolar disorder, ADHD and healthy controls",
    "ages": "21–50 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "DWI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition"
    ],
    "issues": [
      "A few participants (about 3%) have BOLD but no T1w"
    ],
    "source": {
      "label": "OpenNeuro ds000030",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds000030"
    },
    "paper": {
      "label": "Poldrack et al. 2016, Scientific Data",
      "url": "https://doi.org/10.1038/sdata.2016.110"
    }
  },
  "WU120": {
    "design": "cross-sectional; healthy right-handed young adults scanned at Washington University (eyes-open rest)",
    "ages": "18–32 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "No SliceTiming in the sidecars (README: interleaved ascending)",
      "One or more rest runs per subject"
    ],
    "source": {
      "label": "OpenNeuro ds000243",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds000243"
    },
    "paper": {
      "label": "Power et al. 2017, PLOS ONE",
      "url": "https://doi.org/10.1371/journal.pone.0182939"
    }
  },
  "Yale Highres": {
    "design": "cross-sectional; healthy adults, six eyes-open rest runs (36 min) each",
    "ages": "18–58 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "No JSON sidecars and non-BIDS file names in the release",
      "NIfTI header TR is wrong (1.0 s); protocol PDF gives 0.956 s",
      "No SliceTiming and no field maps; 3 rest runs missing at the source"
    ],
    "source": {
      "label": "INDI (FCP retrospective)",
      "access": "open",
      "url": "https://fcon_1000.projects.nitrc.org/indi/retro/yale_hires.html"
    },
    "paper": {
      "label": "Finn et al. 2015, Nature Neuroscience",
      "url": "https://doi.org/10.1038/nn.4135"
    }
  },
  "Yale NeuroConnect": {
    "design": "cross-sectional; diagnostically and demographically diverse adults scanned at Yale (rest + six tasks)",
    "groups": "Transdiagnostic sample: various psychiatric diagnoses and none",
    "ages": "18–73 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "clinical scales",
      "questionnaires"
    ],
    "issues": [
      "T1w images are released already skull-stripped (brain only)",
      "A few participants miss one functional run or the T2w"
    ],
    "source": {
      "label": "OpenNeuro ds007286",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds007286"
    },
    "paper": {
      "label": "Samardzija et al. 2025, medRxiv preprint",
      "url": "https://doi.org/10.1101/2025.07.15.25331595"
    }
  },
  "Partly Cloudy": {
    "design": "cross-sectional; children aged 3–12 and adults watching a short animated film (Partly Cloudy)",
    "ages": "3–39 y",
    "category": "development",
    "modalities": [
      "T1w",
      "task fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "cognition"
    ],
    "issues": [
      "fMRI is a 5.6-min movie-watching run, not rest",
      "Two scanners, child and adult head coils, and two voxel sizes (3 vs 3.13 mm) across participants"
    ],
    "source": {
      "label": "OpenNeuro ds000228",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds000228"
    },
    "paper": {
      "label": "Richardson et al. 2018, Nature Communications",
      "url": "https://doi.org/10.1038/s41467-018-03399-2"
    }
  },
  "openDBS": {
    "design": "longitudinal (5 time points over 1 year); Parkinson's patients with MRI-compatible DBS, rest scans under several stimulation settings",
    "groups": "Parkinson's disease patients with deep brain stimulation",
    "treatment": "deep brain stimulation; rest scans with stimulation off and under several settings",
    "ages": "40–67 y",
    "category": "neurological",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "issues": [
      "No participants.tsv in the release (age/sex only in the paper supplement)",
      "Post-operative T1w and BOLD carry susceptibility artefacts from the DBS leads and wires",
      "Rest runs split by stimulation condition (OFF, HFS, LFS, VFS); no SliceTiming; high head motion in many runs"
    ],
    "source": {
      "label": "OpenNeuro ds005849",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds005849"
    },
    "paper": {
      "label": "Ren et al. 2026, Nature Neuroscience",
      "url": "https://doi.org/10.1038/s41593-026-02228-w"
    }
  },
  "SRPBS Traveling Subjects": {
    "design": "traveling-subject study; the same nine people scanned at up to 12 site/scanner combinations, some sites on several days",
    "sites": 12,
    "groups": "Healthy volunteers",
    "ages": "24–32 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "No scan dates in the release; one age per person",
      "Some sessions list more SliceTiming entries than slices; those timings cannot be used"
    ],
    "source": {
      "label": "SRPBS Traveling Subject MRI Dataset (BICR)",
      "access": "registration",
      "url": "https://bicr-resource.atr.jp/srpbsts/"
    },
    "paper": {
      "label": "Yamashita et al. 2019, PLoS Biology",
      "url": "https://doi.org/10.1371/journal.pbio.3000042"
    }
  },
  "SRPBS": {
    "design": "cross-sectional; Japanese psychiatric patients and healthy controls (SRPBS Multidisorder MRI, unrestricted)",
    "sites": 11,
    "groups": "Depression, schizophrenia spectrum, autism, bipolar disorder, chronic pain and healthy controls",
    "ages": "16–80 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI",
      "field maps"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "handedness",
      "clinical scales"
    ],
    "issues": [
      "Rest fMRI released as one 3D NIfTI per volume without TR; TR and slice order come from the protocol tables",
      "Field maps only at some sites; one GE site's field maps do not align with the BOLD",
      "Slice order ambiguous (\"ascending interleaved\") at three sites"
    ],
    "source": {
      "label": "SRPBS / DecNef Brain Data Repository",
      "access": "registration",
      "url": "https://bicr-resource.atr.jp/srpbsopen/"
    },
    "paper": {
      "label": "Tanaka et al. 2021, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-021-01004-8"
    }
  },
  "HBN": {
    "design": "cross-sectional; New York-area children and adolescents, many with psychiatric or learning concerns",
    "sites": 4,
    "groups": "transdiagnostic psychiatric and learning disorders",
    "ages": "5–21 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "FLAIR",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps",
      "EEG"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "diagnosis",
      "cognition",
      "questionnaires",
      "genetics"
    ],
    "issues": [
      "Field-map type differs by site (spin-echo AP/PA pairs vs phase-difference GRE)",
      "The rest BOLD sequence changes across releases (CMRR vs ABCD multiband)"
    ],
    "source": {
      "label": "INDI",
      "access": "registration",
      "url": "https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/"
    },
    "paper": {
      "label": "Alexander et al. 2017, Scientific Data",
      "url": "https://doi.org/10.1038/sdata.2017.181"
    }
  },
  "BrainLat": {
    "design": "cross-sectional; patients with neurodegenerative diseases and healthy controls from five Latin American countries",
    "sites": 8,
    "groups": "Alzheimer's disease, behavioral-variant FTD, Parkinson's disease, multiple sclerosis and healthy controls",
    "ages": "21–89 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI",
      "EEG"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition",
      "handedness"
    ],
    "issues": [
      "Provider defacing removed part of the frontal brain in about 40% of one site's T1w",
      "Rest fMRI for only part of the participants; TR differs by site, header TR disagrees with the sidecar at some sites",
      "One site has a very slow TR (about 5.3–5.6 s)"
    ],
    "source": {
      "label": "Synapse (BrainLat)",
      "access": "application",
      "url": "https://www.synapse.org/Synapse:syn51549340"
    },
    "paper": {
      "label": "Prado et al. 2023, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-023-02806-8"
    }
  },
  "NSPN": {
    "design": "longitudinal (up to 3 visits: baseline, 6 months, 1–3-year follow-up); community adolescents and young adults",
    "ages": "14–26 y",
    "category": "development",
    "modalities": [
      "rest fMRI"
    ],
    "routes": [
      "sMRI",
      "resting fMRI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "questionnaires",
      "clinical scales"
    ],
    "issues": [
      "No raw T1w: the anatomy is an MPM-derived T1 map, already brain-masked.",
      "Multi-echo rest fMRI (3 echoes) without sidecars; echo times are only in the authors' ME-ICA script.",
      "No field maps; some visits lack an age."
    ],
    "source": {
      "label": "CAM:IDE Data Access Portal (NSPN:Open)",
      "access": "application",
      "url": "https://portal.camide.cam.ac.uk/overview/6"
    },
    "paper": {
      "label": "Kiddle et al. 2018, International Journal of Epidemiology",
      "url": "https://doi.org/10.1093/ije/dyx117"
    }
  },
  "Synesthesia": {
    "design": "cross-sectional; synaesthetes and non-synaesthete controls, HCP Lifespan (D/A) protocol at Sussex",
    "groups": "Synaesthetes and non-synaesthete controls",
    "ages": "18–68 y",
    "category": "clinical-other",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "field maps"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "clinical scales",
      "questionnaires"
    ],
    "issues": [
      "participants.json still holds template \"TODO\" descriptions; age and sex marked as unverified by the owners"
    ],
    "source": {
      "label": "OpenNeuro ds004466",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds004466"
    },
    "paper": {
      "label": "Racey et al. 2023, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-023-02664-4"
    }
  },
  "Yale Lowres": {
    "design": "cross-sectional; healthy adults, eight eyes-open rest runs (48 min) each",
    "ages": "18–66 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "No JSON sidecars and non-BIDS file names in the release",
      "NIfTI header TR is wrong (1.0 s); protocol PDF gives 1.55 s",
      "No SliceTiming and no field maps"
    ],
    "source": {
      "label": "INDI (FCP retrospective)",
      "access": "open",
      "url": "https://fcon_1000.projects.nitrc.org/indi/retro/yale_lowres.html"
    }
  },
  "QTIM": {
    "design": "mostly cross-sectional with a retest / longitudinal subsample (up to 2 visits); twins and siblings, mostly young adults",
    "ages": "12–30 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "handedness"
    ],
    "issues": [
      "T1w orientation changed during collection (coronal vs sagittal); a vascular pulsation artefact differs between the two.",
      "No field maps.",
      "Twin and sibling families: subjects are not independent (family_id)."
    ],
    "source": {
      "label": "OpenNeuro ds004169",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds004169"
    },
    "paper": {
      "label": "Strike et al. 2019, Cerebral Cortex",
      "url": "https://doi.org/10.1093/cercor/bhy002"
    }
  },
  "BIND": {
    "design": "longitudinal clinical archive (1–5 MRI sessions per patient); patients of all ages scanned in routine care",
    "sites": 3,
    "groups": "diverse neurological and other clinical conditions",
    "ages": "1–86 y",
    "category": "clinical-other",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "PET"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "No SliceTiming, phase-encoding direction or field maps for BOLD",
      "Clinical protocols: some sessions have no 3D T1w or only a post-contrast T1w"
    ],
    "source": {
      "label": "BDSP (Brain Data Science Platform)",
      "access": "application",
      "url": "https://bdsp.io/content/n1vba1x5qt62frfjem65/1.0/"
    },
    "paper": {
      "label": "Maschke et al. 2025, medRxiv",
      "url": "https://doi.org/10.1101/2025.10.01.25337054"
    }
  },
  "SelfRegulation": {
    "design": "longitudinal (2 scanning sessions, up to 4 session folders); healthy adults doing self-regulation tasks and rest",
    "ages": "18–45 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "field maps"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "cognition",
      "questionnaires"
    ],
    "issues": [
      "About 1 in 6 sessions has no T1w",
      "No scan dates in the release, so intervals between sessions are unknown"
    ],
    "source": {
      "label": "OpenNeuro ds004636",
      "access": "open",
      "url": "https://openneuro.org/datasets/ds004636"
    },
    "paper": {
      "label": "Bissett et al. 2024, Scientific Data",
      "url": "https://doi.org/10.1038/s41597-024-03636-y"
    }
  },
  "FCON1000": {
    "design": "cross-sectional; independent resting-state samples from 11 sites, mostly healthy volunteers",
    "sites": 11,
    "groups": "healthy volunteers; one site of adults with ADHD",
    "ages": "13–85 y",
    "parts": [
      {
        "name": "ICBM",
        "subjects": 55,
        "about": "Healthy adults aged 19–85, three resting-state scans each.",
        "design": "cross-sectional; healthy adults, three rest scans each",
        "ages": "19–85 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "handedness"
        ],
        "issues": [
          "Three rest runs per subject; about 58% of runs (4 mm slices) cover only 92 mm, cutting cerebellum or vertex.",
          "About a third of subjects have only these short-coverage runs.",
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (ICBM)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        }
      },
      {
        "name": "Ann Arbor a",
        "subjects": 21,
        "about": "Healthy volunteers aged 13–40 scanned at rest in Ann Arbor.",
        "design": "cross-sectional; healthy adolescents and adults, one rest scan",
        "ages": "13–40 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "handedness"
        ],
        "issues": [
          "3 of 25 released subjects lack a usable rest file (2 missing, 1 misspelled filename).",
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (AnnArbor_a)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        }
      },
      {
        "name": "Baltimore",
        "subjects": 23,
        "about": "Healthy adults aged 20–40 scanned at rest in Baltimore.",
        "design": "cross-sectional; healthy adults, one rest scan",
        "ages": "20–40 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (Baltimore)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        }
      },
      {
        "name": "Bangor",
        "subjects": 20,
        "about": "Healthy men aged 19–38 scanned at rest in Bangor.",
        "design": "cross-sectional; healthy men, one rest scan",
        "ages": "19–38 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "All participants are male.",
          "Rest scans cover only 102 mm in the slice direction (34 × 3 mm).",
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (Bangor)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        }
      },
      {
        "name": "Berlin (Margulies)",
        "subjects": 26,
        "about": "Healthy adults aged 23–44 scanned at rest in Berlin.",
        "design": "cross-sectional; healthy adults, one rest scan",
        "ages": "23–44 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "Rest scans acquired without fat suppression.",
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (Berlin_Margulies)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        }
      },
      {
        "name": "Milwaukee b",
        "subjects": 46,
        "about": "Healthy middle-aged and older adults aged 44–65 from Milwaukee.",
        "design": "cross-sectional; healthy middle-aged and older adults, one rest scan",
        "ages": "44–65 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (Milwaukee_b)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        }
      },
      {
        "name": "New York a ADHD",
        "subjects": 25,
        "about": "Adults with ADHD aged 20–50 scanned at rest at NYU.",
        "design": "cross-sectional; adults with ADHD, one rest scan",
        "groups": "adults with ADHD",
        "ages": "20–50 y",
        "category": "psychiatric",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex",
          "diagnosis",
          "clinical scales"
        ],
        "issues": [
          "ADHD severity scores come in a separate Excel file, not in participants.tsv.",
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (NewYork_a_ADHD)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Castellanos et al. 2008, Biological Psychiatry",
          "url": "https://doi.org/10.1016/j.biopsych.2007.06.025"
        }
      },
      {
        "name": "New York b",
        "subjects": 20,
        "about": "Healthy adults aged 18–46 scanned at rest in New York.",
        "design": "cross-sectional; healthy adults, one rest scan",
        "ages": "18–46 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (NewYork_b)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        }
      },
      {
        "name": "Newark",
        "subjects": 18,
        "about": "Healthy adults aged 21–39 scanned at rest in Newark.",
        "design": "cross-sectional; healthy adults, one rest scan",
        "ages": "21–39 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "One released subject has no T1w; one T1w looks stretched at the top of the brain.",
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (Newark)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        }
      },
      {
        "name": "Oxford",
        "subjects": 22,
        "about": "Healthy adults aged 20–35 scanned at rest in Oxford.",
        "design": "cross-sectional; healthy adults, one rest scan",
        "ages": "20–35 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (Oxford)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        }
      },
      {
        "name": "Queensland",
        "subjects": 19,
        "about": "Healthy adults aged 20–34 scanned at rest in Queensland.",
        "design": "cross-sectional; healthy adults, one rest scan",
        "ages": "20–34 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "One rest run is shorter (145 vs 190 volumes); its first 5 volumes were not removed.",
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (Queensland)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        }
      },
      {
        "name": "Dallas",
        "subjects": 24,
        "about": "Healthy adults aged 20–71 scanned at rest in Dallas.",
        "design": "cross-sectional; healthy adults, one rest session",
        "ages": "20–71 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No field maps or slice timing at the source; TR only in the NIfTI header.",
          "Only a skull-stripped T1w is released for this site (no raw T1w)."
        ],
        "source": {
          "label": "INDI FCP Classic (Dallas)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        },
        "added": "2026-12-10"
      },
      {
        "name": "Leipzig",
        "subjects": 36,
        "about": "Healthy adults aged 20–42 scanned at rest in Leipzig.",
        "design": "cross-sectional; healthy adults, one rest session",
        "ages": "20–42 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No field maps or slice timing at the source; TR only in the NIfTI header.",
          "Only a skull-stripped T1w is released for this site (no raw T1w).",
          "One subject has no T1w and is left out."
        ],
        "source": {
          "label": "INDI FCP Classic (Leipzig)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        },
        "added": "2026-12-10"
      },
      {
        "name": "New Haven b",
        "subjects": 16,
        "about": "Healthy adults aged 18–42 scanned at rest in New Haven.",
        "design": "cross-sectional; healthy adults, one rest session",
        "ages": "18–42 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No field maps or slice timing at the source; TR only in the NIfTI header.",
          "Only a skull-stripped T1w is released for this site (no raw T1w).",
          "Several rest runs per subject (63 runs in 16 subjects)."
        ],
        "source": {
          "label": "INDI FCP Classic (New Haven b)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        },
        "added": "2026-12-10"
      },
      {
        "name": "Orangeburg",
        "subjects": 20,
        "about": "Healthy adults aged 20–55 scanned at rest in Orangeburg.",
        "design": "cross-sectional; healthy adults, one rest session",
        "ages": "20–55 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No field maps or slice timing at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (Orangeburg)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        },
        "added": "2026-12-10"
      },
      {
        "name": "Palo Alto",
        "subjects": 17,
        "about": "Healthy adults aged 22–46 scanned at rest in Palo Alto.",
        "design": "cross-sectional; healthy adults, one rest session",
        "ages": "22–46 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No field maps or slice timing at the source; TR only in the NIfTI header.",
          "Some file names at the source carry typos (e.g. \"tast-rest\")."
        ],
        "source": {
          "label": "INDI FCP Classic (Palo Alto)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        },
        "added": "2026-12-10"
      },
      {
        "name": "Saint Louis",
        "subjects": 31,
        "about": "Healthy adults aged 21–29 scanned at rest in Saint Louis.",
        "design": "cross-sectional; healthy adults, one rest session",
        "ages": "21–29 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "No field maps or slice timing at the source; TR only in the NIfTI header.",
          "Some file names at the source carry typos (e.g. \"tast-rest\")."
        ],
        "source": {
          "label": "INDI FCP Classic (Saint Louis)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        },
        "added": "2026-12-10"
      },
      {
        "name": "New York a",
        "subjects": 80,
        "about": "Healthy children and adults aged 8–49 scanned at rest at NYU.",
        "design": "cross-sectional; healthy children and adults, one rest scan",
        "ages": "8–49 y",
        "category": "healthy-lifespan",
        "modalities": [
          "T1w",
          "rest fMRI"
        ],
        "longitudinal": false,
        "phenotypes": [
          "age",
          "sex"
        ],
        "issues": [
          "participants.tsv has a broken header: the age column is labelled \"score psych_eval\".",
          "No BOLD JSON sidecars at the source; TR only in the NIfTI header."
        ],
        "source": {
          "label": "INDI FCP Classic (NewYork_a)",
          "access": "open",
          "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
        },
        "paper": {
          "label": "Biswal et al. 2010, PNAS",
          "url": "https://doi.org/10.1073/pnas.0911855107"
        },
        "added": "2026-12-15"
      }
    ],
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "No field maps or slice timing at any site; TR only in NIfTI headers.",
      "Scan parameters differ by site (TR 2.0–2.5 s, 123–295 volumes).",
      "ICBM: most rest runs cover only 92 mm, cutting cerebellum or vertex."
    ],
    "source": {
      "label": "INDI FCP Classic (1000 Functional Connectomes)",
      "access": "open",
      "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
    },
    "paper": {
      "label": "Biswal et al. 2010, PNAS",
      "url": "https://doi.org/10.1073/pnas.0911855107"
    }
  },
  "FCON1000 Beijing": {
    "design": "cross-sectional; healthy young adults, one rest scan",
    "ages": "18–26 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "One rest scan was acquired in a different orientation.",
      "A few T1w/rest files have misspelled names at the source (about 3% of subjects).",
      "No field maps or slice timing at the source; TR only in the NIfTI header."
    ],
    "source": {
      "label": "INDI FCP Classic (Beijing_Zang)",
      "access": "open",
      "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
    },
    "paper": {
      "label": "Biswal et al. 2010, PNAS",
      "url": "https://doi.org/10.1073/pnas.0911855107"
    }
  },
  "FCON1000 Cambridge": {
    "design": "cross-sectional; healthy young adults, one rest scan",
    "ages": "18–30 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "handedness"
    ],
    "issues": [
      "One T1w file has a misspelled name at the source (.gz without .nii).",
      "No field maps or slice timing at the source; TR only in the NIfTI header."
    ],
    "source": {
      "label": "INDI FCP Classic (Cambridge_Buckner)",
      "access": "open",
      "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
    },
    "paper": {
      "label": "Biswal et al. 2010, PNAS",
      "url": "https://doi.org/10.1073/pnas.0911855107"
    }
  },
  "FCON1000 Oulu": {
    "design": "cross-sectional; healthy young adults, one rest scan",
    "ages": "20–23 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "rest fMRI"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "handedness"
    ],
    "issues": [
      "No field maps or slice timing at the source; TR only in the NIfTI header."
    ],
    "source": {
      "label": "INDI FCP Classic (Oulu)",
      "access": "open",
      "url": "https://fcon_1000.projects.nitrc.org/fcpClassic/FcpTable.html"
    },
    "paper": {
      "label": "Biswal et al. 2010, PNAS",
      "url": "https://doi.org/10.1073/pnas.0911855107"
    }
  },
  "Calgary Preschool": {
    "design": "longitudinal (up to 25 visits, about yearly); passive-viewing resting-state fMRI (awake, watching a movie of their choice); children without premature birth or diagnosed developmental conditions",
    "ages": "2–13 y",
    "category": "development",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "DWI",
      "ASL"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "handedness",
      "questionnaires",
      "cognition"
    ],
    "issues": [
      "resting-state fMRI was acquired during passive movie viewing (movie not recorded), not eyes-open fixation",
      "Talairach-based eTIV is unreliable below about 3 y; use brain volume instead",
      "no field maps, so no distortion correction",
      "cognitive and questionnaire scores are available on request only"
    ],
    "source": {
      "label": "CONP (Calgary Preschool MRI Dataset)",
      "access": "open",
      "url": "https://github.com/CONP-PCNO/Calgary-Preschool-MRI-Dataset"
    },
    "paper": {
      "label": "Reynolds et al. 2020, Data in Brief",
      "url": "https://doi.org/10.1016/j.dib.2020.105224"
    }
  },
  "EMBARC": {
    "design": "randomized placebo-controlled sertraline trial; MRI at baseline and after 1 week of treatment (controls: 1-week retest)",
    "sites": 4,
    "groups": "early-onset recurrent major depressive disorder and healthy controls",
    "treatment": "double-blind sertraline vs placebo for 8 weeks",
    "ages": "18–66 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "ASL",
      "EEG"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "clinical scales"
    ],
    "issues": [
      "Philips BOLD runs (2 of 4 sites) carry no slice-timing information"
    ],
    "source": {
      "label": "NIMH Data Archive (NDA)",
      "access": "application",
      "url": "https://nda.nih.gov/"
    },
    "paper": {
      "label": "Trivedi et al. 2016, Journal of Psychiatric Research",
      "url": "https://doi.org/10.1016/j.jpsychires.2016.03.001"
    }
  },
  "CAN-BIND": {
    "design": "longitudinal (baseline, week 2, week 8); escitalopram treatment of major depression, plus healthy controls",
    "sites": 6,
    "groups": "major depressive disorder and healthy controls",
    "treatment": "open-label escitalopram for 8 weeks",
    "ages": "18–61 y",
    "category": "psychiatric",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI",
      "EEG"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "clinical scales",
      "questionnaires"
    ],
    "issues": [
      "Some follow-up visits have rest BOLD without a same-visit T1w"
    ],
    "source": {
      "label": "Brain-CODE (Ontario Brain Institute)",
      "access": "application",
      "url": "https://www.braincode.ca/"
    },
    "paper": {
      "label": "Lam et al. 2016, BMC Psychiatry",
      "url": "https://doi.org/10.1186/s12888-016-0785-x"
    }
  },
  "CHCP": {
    "design": "cross-sectional; healthy Chinese adults scanned with an HCP-style protocol",
    "ages": "18–79 y",
    "category": "healthy-lifespan",
    "modalities": [
      "T1w",
      "T2w",
      "rest fMRI",
      "task fMRI",
      "DWI",
      "field maps"
    ],
    "longitudinal": false,
    "phenotypes": [
      "age",
      "sex",
      "cognition"
    ],
    "issues": [
      "Raw release has no JSON sidecars; acquisition parameters come from the NIfTI headers",
      "Multiband rest BOLD without slice-timing information"
    ],
    "source": {
      "label": "Science Data Bank (ScienceDB)",
      "access": "application",
      "url": "https://www.scidb.cn/"
    },
    "paper": {
      "label": "Ge et al. 2023, Nature Neuroscience",
      "url": "https://doi.org/10.1038/s41593-022-01215-1"
    }
  },
  "RBC-BHRC": {
    "design": "longitudinal (baseline and a follow-up about 3 years later); school children from São Paulo and Porto Alegre",
    "sites": 2,
    "groups": "children oversampled for family risk of psychiatric disorders and a random school sample",
    "ages": "6–18 y",
    "category": "development",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "clinical scales"
    ],
    "issues": [
      "The public release repeats the baseline age at follow-up visits"
    ],
    "source": {
      "label": "RBC (INDI)",
      "access": "open",
      "url": "https://reprobrainchart.github.io/"
    },
    "paper": {
      "label": "Salum et al. 2015, Int J Methods Psychiatr Res",
      "url": "https://doi.org/10.1002/mpr.1459"
    }
  },
  "ACT": {
    "design": "randomized 2 × 2 factorial trial; MRI at baseline, 6, 12 and 18 months; older adults with amnestic MCI",
    "sites": 3,
    "groups": "amnestic mild cognitive impairment",
    "treatment": "6 months of cycling plus speed-of-processing training, cycling only, training only, or stretching and mental-activity control",
    "ages": "65–90 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "FLAIR",
      "rest fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition"
    ],
    "source": {
      "label": "ACT trial (NCT03313895), collaborator data",
      "access": "application",
      "url": "https://clinicaltrials.gov/study/NCT03313895"
    },
    "paper": {
      "label": "Yu et al. 2018, Trials",
      "url": "https://doi.org/10.1186/s13063-018-3054-0"
    }
  },
  "BREATHE": {
    "design": "randomized trial; up to 4 MRI visits; older adults with MCI, plus a small healthy-control arm",
    "sites": 2,
    "groups": "mild cognitive impairment and healthy controls",
    "treatment": "8 weeks of resonance-frequency breathing plus speed-of-processing training, relaxation plus training, or relaxation only (controls: breathing plus training)",
    "ages": "60–88 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex",
      "diagnosis",
      "cognition"
    ],
    "issues": [
      "AP/PA EPI field maps with the same phase-encoding direction in some sessions cannot be used for distortion correction"
    ],
    "source": {
      "label": "BREATHE trial (NCT04522791), collaborator data",
      "access": "application",
      "url": "https://clinicaltrials.gov/study/NCT04522791"
    },
    "paper": {
      "label": "Lin et al. 2021, Trials",
      "url": "https://doi.org/10.1186/s13063-021-05530-z"
    }
  },
  "CogTE": {
    "design": "randomized trial; MRI at baseline, after training and at 6-month follow-up; older adults with amnestic MCI",
    "groups": "amnestic mild cognitive impairment",
    "treatment": "6 weeks of vision-based speed-of-processing training vs mental leisure activities (active control)",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "rest fMRI",
      "task fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "issues": [
      "Some baseline sessions have field-map magnitude images without a phase-difference image"
    ],
    "source": {
      "label": "Vision-based speed of processing trial (NCT02559063), collaborator data",
      "access": "application",
      "url": "https://clinicaltrials.gov/study/NCT02559063"
    },
    "paper": {
      "label": "Lin et al. 2020, NeuroImage",
      "url": "https://doi.org/10.1016/j.neuroimage.2020.116730"
    }
  },
  "pSOPT": {
    "design": "randomized trial; 3 MRI visits; older adults with MCI or subjective cognitive impairment",
    "groups": "mild cognitive impairment and subjective cognitive impairment",
    "treatment": "6 weeks (18 sessions) of personalized speed-of-processing training guided by heart rate variability vs mental leisure activities",
    "ages": "61–88 y",
    "category": "aging-dementia",
    "modalities": [
      "T1w",
      "rest fMRI",
      "DWI"
    ],
    "longitudinal": true,
    "phenotypes": [
      "age",
      "sex"
    ],
    "issues": [
      "Images released defaced",
      "AP/PA EPI field maps with the same phase-encoding direction in many sessions cannot be used for distortion correction"
    ],
    "source": {
      "label": "CogT pSOPT study (NCT06005038), collaborator data",
      "access": "application",
      "url": "https://clinicaltrials.gov/study/NCT06005038"
    }
  }
};

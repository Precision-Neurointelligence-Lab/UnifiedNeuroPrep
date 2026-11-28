FROM python:3.11.5-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends dcm2niix \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/unifiedneuroprep
COPY containers/eeg-requirements.lock.txt /tmp/eeg-requirements.lock.txt
RUN python3 -m venv /opt/unifiedneuroprep-venv \
    && /opt/unifiedneuroprep-venv/bin/python -m pip install --no-cache-dir --only-binary=:all: \
         -r /tmp/eeg-requirements.lock.txt
COPY pyproject.toml /opt/unifiedneuroprep/
COPY src /opt/unifiedneuroprep/src
COPY pipelines/eeg/generic/preprocess.py /opt/unifiedneuroprep/pipelines/eeg/generic/preprocess.py
COPY pipelines/eeg/generic/advanced.py /opt/unifiedneuroprep/pipelines/eeg/generic/advanced.py
COPY pipelines/eeg/templates/source_annots /opt/unifiedneuroprep/pipelines/eeg/templates/source_annots
COPY pipelines/fmri/02_denoise_roi_fc/denoise_roi_fc.py /opt/unifiedneuroprep/pipelines/fmri/02_denoise_roi_fc/denoise_roi_fc.py
COPY pipelines/fmri/generic/run_fc.py /opt/unifiedneuroprep/pipelines/fmri/generic/run_fc.py
RUN /opt/unifiedneuroprep-venv/bin/python -m pip install --no-cache-dir .
ENV PATH=/opt/unifiedneuroprep-venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 UNIFIEDNEUROPREP_HOME=/opt/unifiedneuroprep
ENTRYPOINT ["unifiedneuroprep"]

ARG AIRFLOW_VERSION=3.4.0
FROM apache/airflow:${AIRFLOW_VERSION}-python3.12

# The official image's default USER is "airflow" and its pip wrapper refuses
# root, so never switch users here. Packages land in the image's .local
# virtualenv (/home/airflow/.local), which the entrypoint puts on PYTHONPATH
# for every runtime uid - including the 1000:0 override from compose.yaml.
COPY requirements.txt /requirements.txt
RUN pip install --no-cache-dir -r /requirements.txt

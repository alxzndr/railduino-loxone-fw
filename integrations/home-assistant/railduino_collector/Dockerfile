# Built straight on the upstream Python image rather than a Home Assistant
# base image: this add-on runs one long-lived process and needs no bashio or s6.
FROM python:3.12-alpine

RUN pip install --no-cache-dir paho-mqtt

COPY collector.py /collector.py
COPY run.sh /run.sh
RUN chmod +x /run.sh

ENTRYPOINT ["/run.sh"]

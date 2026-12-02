"""Small helpers around paho-mqtt 2.x."""
import json
import time

import paho.mqtt.client as mqtt

from dna import config


def make_client(client_id: str, on_message=None, subscribe=(), connect=True, retries=30) -> mqtt.Client:
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=True)
    c.max_queued_messages_set(0)
    c.max_inflight_messages_set(100)

    def _on_connect(client, userdata, flags, rc, props=None):
        for topic in subscribe:
            client.subscribe(topic, qos=config.MQTT_QOS)

    c.on_connect = _on_connect
    if on_message:
        c.on_message = on_message
    if connect:
        for i in range(retries):
            try:
                c.connect(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
                break
            except OSError:
                if i == retries - 1:
                    raise
                time.sleep(1)
        c.loop_start()
    return c


def publish_json(client: mqtt.Client, topic: str, obj, qos=None, retain=False):
    return client.publish(topic, json.dumps(obj, separators=(",", ":")),
                          qos=config.MQTT_QOS if qos is None else qos, retain=retain)

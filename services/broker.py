"""Embedded MQTT broker (amqtt, pure Python). Drop-in stand-in for Eclipse Mosquitto:
if a Mosquitto broker is already listening on MQTT_HOST:MQTT_PORT, use that instead.

    python -m services.broker
"""
import asyncio
import logging
import socket

from amqtt.broker import Broker

from dna import config

log = logging.getLogger("broker")


def broker_running(host=config.MQTT_HOST, port=config.MQTT_PORT) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


BROKER_CONFIG = {
    "listeners": {"default": {"type": "tcp", "bind": f"{config.MQTT_HOST}:{config.MQTT_PORT}",
                              "max_connections": 200}},
    "plugins": {
        "amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True},
    },
}


async def main():
    if broker_running():
        log.info("A broker is already listening on %s:%s - nothing to do.", config.MQTT_HOST, config.MQTT_PORT)
        return
    broker = Broker(BROKER_CONFIG)
    await broker.start()
    log.info("MQTT broker listening on %s:%s", config.MQTT_HOST, config.MQTT_PORT)
    try:
        await asyncio.Event().wait()
    finally:
        await broker.shutdown()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [broker] %(message)s")
    logging.getLogger("amqtt").setLevel(logging.WARNING)
    logging.getLogger("transitions").setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass

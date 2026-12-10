"""Best-effort MQTT: publish each transition to ``nornir/capture/<id>``. Silent no-op without paho or a host."""

import json
import logging
from typing import Any

log = logging.getLogger(__name__)

TOPIC_PREFIX = "nornir/capture/"


class TransitionPublisher:
    """Publishes JSON transition messages; any failure disables it for the rest of the process."""

    _client: Any

    def __init__(self, host: str, port: int) -> None:
        self._client = None
        if not host:
            return
        try:
            import paho.mqtt.client as paho  # optional; the nornir image ships paho-mqtt 2.x
        except ImportError:
            return
        try:
            try:
                client = paho.Client(paho.CallbackAPIVersion.VERSION2)
            except AttributeError:  # paho 1.x
                client = paho.Client()
            client.connect_async(host, port, 60)
            client.loop_start()
            self._client = client
        except Exception as e:  # noqa: BLE001 - best effort by design
            log.debug("MQTT disabled: %s", type(e).__name__)
            self._client = None

    def publish(self, capture_id: str, message: dict[str, Any]) -> None:
        """Publish one message; drop it quietly on any error."""
        if self._client is None:
            return
        try:
            self._client.publish(TOPIC_PREFIX + capture_id, json.dumps(message), qos=0)
        except Exception as e:  # noqa: BLE001 - best effort by design
            log.debug("MQTT publish failed: %s", type(e).__name__)

    def close(self) -> None:
        """Stop the network loop."""
        if self._client is None:
            return
        try:
            self._client.loop_stop()
            self._client.disconnect()
        except Exception as e:  # noqa: BLE001 - best effort by design
            log.debug("MQTT close failed: %s", type(e).__name__)
        self._client = None

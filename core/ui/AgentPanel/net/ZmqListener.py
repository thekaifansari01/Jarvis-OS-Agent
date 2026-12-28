import queue
import json
import sys
import time
import zmq

from PyQt5.QtCore import QThread, pyqtSignal


def _log_error(msg):
    if sys.__stderr__ is not None:
        try:
            sys.__stderr__.write(msg + "\n")
        except Exception:
            pass


class AgentZmqListener(QThread):
    status_received = pyqtSignal(dict)
    fast_status_received = pyqtSignal(dict)
    gui_overlay_received = pyqtSignal(dict)
    typing_status_received = pyqtSignal(dict)
    screen_canvas_received = pyqtSignal(dict)
    confirmation_requested = pyqtSignal(dict)

    def __init__(self):
        super().__init__()
        self.reply_queue = queue.Queue()
        self.canvas_feedback_queue = queue.Queue()
        self._running = True

    def send_decision(self, payload: dict):
        self.reply_queue.put_nowait(payload)

    def send_canvas_feedback(self, payload: dict):
        if isinstance(payload, dict):
            try:
                self.canvas_feedback_queue.put_nowait(dict(payload))
            except Exception:
                pass

    def stop(self):
        self._running = False
        self.wait(300)

    def run(self):
        context = zmq.Context()

        sub_socket = context.socket(zmq.SUB)
        sub_socket.setsockopt(zmq.LINGER, 0)
        sub_socket.connect("tcp://127.0.0.1:5555")
        sub_socket.setsockopt_string(zmq.SUBSCRIBE, "AGENT_UPDATE")
        sub_socket.setsockopt_string(zmq.SUBSCRIBE, "FAST_UPDATE")
        sub_socket.setsockopt_string(zmq.SUBSCRIBE, "GUI_OVERLAY")
        sub_socket.setsockopt_string(zmq.SUBSCRIBE, "TYPING_UPDATE")
        sub_socket.setsockopt_string(zmq.SUBSCRIBE, "SCREEN_CANVAS")

        confirm_pull = context.socket(zmq.PULL)
        confirm_pull.setsockopt(zmq.LINGER, 0)
        try:
            confirm_pull.bind("tcp://127.0.0.1:5556")
        except Exception:
            confirm_pull.connect("tcp://127.0.0.1:5556")

        confirm_push = context.socket(zmq.PUSH)
        confirm_push.setsockopt(zmq.LINGER, 200)
        confirm_push.setsockopt(zmq.SNDTIMEO, 300)
        try:
            confirm_push.bind("tcp://127.0.0.1:5557")
        except Exception:
            confirm_push.connect("tcp://127.0.0.1:5557")

        canvas_push = context.socket(zmq.PUSH)
        canvas_push.setsockopt(zmq.LINGER, 100)
        canvas_push.setsockopt(zmq.SNDTIMEO, 200)
        canvas_push.setsockopt(zmq.SNDHWM, 64)
        try:
            canvas_push.connect("tcp://127.0.0.1:5558")
        except Exception:
            pass

        poller = zmq.Poller()
        poller.register(sub_socket, zmq.POLLIN)
        poller.register(confirm_pull, zmq.POLLIN)

        ready_at = time.monotonic() + 0.20
        ready_sent = False

        while self._running:
            try:
                if not ready_sent and time.monotonic() >= ready_at:
                    ready_sent = True
                    try:
                        canvas_push.send_json({"event": "canvas_ready"}, flags=zmq.NOBLOCK)
                    except Exception:
                        pass

                while not self.canvas_feedback_queue.empty():
                    fb_data = self.canvas_feedback_queue.get_nowait()
                    try:
                        canvas_push.send_json(fb_data, flags=zmq.NOBLOCK)
                    except zmq.Again:
                        break
                    except Exception:
                        pass

                while not self.reply_queue.empty():
                    reply_data = self.reply_queue.get_nowait()
                    try:
                        confirm_push.send_json(reply_data, flags=zmq.NOBLOCK)
                    except zmq.Again:
                        self.reply_queue.put(reply_data)
                        break
                    except Exception:
                        pass

                socks = dict(poller.poll(16))

                if sub_socket in socks and socks[sub_socket] == zmq.POLLIN:
                    latest_agent_raw = None
                    latest_fast_status = None
                    latest_gui_aura = None
                    latest_typing_status = None

                    for _ in range(120):
                        if not self._running:
                            break
                        try:
                            message = sub_socket.recv_string(flags=zmq.NOBLOCK)
                            if " " not in message:
                                continue
                            topic, json_data = message.split(" ", 1)

                            if topic == "AGENT_UPDATE":
                                if '"step": 0' in json_data or '"step":0' in json_data or '"Initialized"' in json_data:
                                    parsed_special = json.loads(json_data)
                                    self.status_received.emit(parsed_special)
                                    latest_agent_raw = None
                                else:
                                    latest_agent_raw = json_data
                            elif topic == "FAST_UPDATE":
                                parsed_fast = json.loads(json_data)
                                if not isinstance(parsed_fast, dict):
                                    continue
                                ev = parsed_fast.get("event", "status")
                                st = parsed_fast.get("state", "")
                                is_final_reply = (ev == "reply" and not bool(parsed_fast.get("streaming", False)))
                                if ev in ("target", "hide", "pulse") or is_final_reply or st in ("done", "aborted", "warning", "error", "hide", "escalate"):
                                    if latest_fast_status is not None:
                                        if not (is_final_reply and latest_fast_status.get("event") == "reply"):
                                            self.fast_status_received.emit(latest_fast_status)
                                        latest_fast_status = None
                                    self.fast_status_received.emit(parsed_fast)
                                else:
                                    latest_fast_status = parsed_fast
                            elif topic == "GUI_OVERLAY":
                                parsed_overlay = json.loads(json_data)
                                if not isinstance(parsed_overlay, dict):
                                    continue
                                ev = parsed_overlay.get("event", "")
                                if ev == "aura":
                                    latest_gui_aura = parsed_overlay
                                else:
                                    if latest_gui_aura is not None:
                                        self.gui_overlay_received.emit(latest_gui_aura)
                                        latest_gui_aura = None
                                    self.gui_overlay_received.emit(parsed_overlay)
                            elif topic == "TYPING_UPDATE":
                                parsed_typing = json.loads(json_data)
                                if not isinstance(parsed_typing, dict):
                                    continue
                                t_status = str(parsed_typing.get("status") or "").strip().lower()
                                if t_status in ("completed", "idle", "hide"):
                                    latest_typing_status = None
                                    self.typing_status_received.emit(parsed_typing)
                                else:
                                    latest_typing_status = parsed_typing
                            elif topic == "SCREEN_CANVAS":
                                parsed_canvas = json.loads(json_data)
                                if isinstance(parsed_canvas, dict):
                                    self.screen_canvas_received.emit(parsed_canvas)
                        except zmq.Again:
                            break
                        except Exception as e:
                            _log_error(f"ZmqListener status decode error: {e}")
                            break

                    if latest_agent_raw is not None:
                        try:
                            self.status_received.emit(json.loads(latest_agent_raw))
                        except Exception as e:
                            _log_error(f"ZmqListener final decode error: {e}")

                    if latest_fast_status is not None:
                        try:
                            self.fast_status_received.emit(latest_fast_status)
                        except Exception as e:
                            _log_error(f"ZmqListener fast decode error: {e}")

                    if latest_gui_aura is not None:
                        try:
                            self.gui_overlay_received.emit(latest_gui_aura)
                        except Exception as e:
                            _log_error(f"ZmqListener gui overlay decode error: {e}")

                    if latest_typing_status is not None:
                        try:
                            self.typing_status_received.emit(latest_typing_status)
                        except Exception as e:
                            _log_error(f"ZmqListener typing decode error: {e}")

                if confirm_pull in socks and socks[confirm_pull] == zmq.POLLIN:
                    for _ in range(100):
                        if not self._running:
                            break
                        try:
                            confirm_data = confirm_pull.recv_json(flags=zmq.NOBLOCK)
                            self.confirmation_requested.emit(confirm_data)
                        except zmq.Again:
                            break
                        except Exception as e:
                            _log_error(f"ZmqListener confirm decode error: {e}")
                            break
            except Exception as e:
                _log_error(f"ZmqListener loop error: {e}")

        try:
            sub_socket.close()
            confirm_pull.close()
            confirm_push.close()
            canvas_push.close()
            context.term()
        except Exception:
            pass

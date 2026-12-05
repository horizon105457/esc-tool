import base64
from importlib.machinery import SourceFileLoader
from importlib.util import spec_from_loader, module_from_spec
import json
from pathlib import Path
from queue import Queue, Empty
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from dronecan.driver.common import AbstractDriver
from dronecan.node import Node

spec = spec_from_loader("esc_tool", SourceFileLoader("esc_tool", str(Path(__file__).with_name("esc-tool"))))
tool = module_from_spec(spec)
spec.loader.exec_module(tool)
P, F = tool.P, tool.F
UID = bytes(range(1, 17))


class Wire(AbstractDriver):
    def __init__(self, incoming, outgoing):
        super().__init__()
        self.incoming, self.outgoing = incoming, outgoing

    def send_frame(self, frame):
        self.outgoing.put(frame)

    def receive(self, timeout=None):
        try:
            return self.incoming.get(timeout=timeout)
        except Empty:
            return None

    def close(self):
        pass


class Tests(unittest.TestCase):
    def setUp(self):
        a, b = Queue(), Queue()
        self.info = P.GetNodeInfo.Response(name="test.esc")
        self.info.hardware_version.unique_id = UID
        self.peer = Node(Wire(a, b), node_id=42, mode=0, node_info=self.info,
                         catch_handler_exceptions=False)
        self.client = Node(Wire(b, a), node_id=120, catch_handler_exceptions=False)
        self.stop = Event()
        self.errors = []
        self.addCleanup(self.check_peer)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = temp.name

    def begin_peer(self):
        def worker():
            try:
                while not self.stop.is_set():
                    self.peer.spin(0.02)
            except Exception as e:
                self.errors.append(e)

        self.thread = Thread(target=worker)
        self.thread.start()

    def check_peer(self):
        self.stop.set()
        if hasattr(self, "thread"):
            self.thread.join()
        self.assertEqual(self.errors, [])

    def run_cli(self, command, **kwargs):
        args = SimpleNamespace(iface="can0", local_id=120, node=42, command=command,
                               uid=kwargs.pop("uid", UID.hex()), **kwargs)
        with patch.object(tool.dc, "make_node", return_value=self.client):
            return tool.run(args)

    def test_parameter_roundtrip(self):
        values = {"direction": ("integer_value", 1), "brake": ("boolean_value", False),
                  "label": ("string_value", "stock"), "gain": ("real_value", 1.0)}
        saved = []
        def on_param(e):
            key = e.request.name.decode() if e.request.name else list(values)[e.request.index:e.request.index+1]
            key = key[0] if isinstance(key, list) and key else key
            if not key or key not in values:
                return P.param.GetSet.Response()
            kind, value = values[key]
            update_kind, update = tool.union(e.request.value)
            if update_kind:
                value = update
                values[key] = kind, value
            r = P.param.GetSet.Response(name=key)
            setattr(r.value, kind, value)
            return r
        def on_save(e):
            saved.append(e.request.opcode)
            return P.param.ExecuteOpcode.Response(ok=True)

        self.peer.add_handler(P.param.GetSet, on_param)
        self.peer.add_handler(P.param.ExecuteOpcode, on_save)
        self.begin_peer()
        self.assertEqual([x["name"] for x in self.run_cli("params")], list(values))
        self.assertIs(self.run_cli("get", name="brake")["value"], False)
        self.assertIs(self.run_cli("set", name="brake", value="true")["value"], True)
        self.assertEqual(self.run_cli("set", name="label", value='"新"')["value"], "新")
        self.assertAlmostEqual(self.run_cli("set", name="gain", value="0.1")["value"], 0.1)
        with self.assertRaisesRegex(ValueError, "UID"):
            self.run_cli("set", name="direction", value="2", uid="ff"*16)
        self.assertEqual(self.run_cli("get", name="direction")["value"], 1)
        self.assertTrue(self.run_cli("save")["save_acknowledged"])
        self.assertEqual(saved, [0])

    def test_amj_decoder(self):
        p = Path(self.temp) / "long-original-firmware-name.amj"
        data = base64.b64encode(b":03000000010203F7\n:00000001FF\n").decode()
        p.write_text(json.dumps({"hex": data}))
        self.assertEqual(tool.load_image(p), b"\x01\x02\x03")

    def test_flash_retry_and_exact_eof(self):
        # 512 bytes force File.Read at offset 512 with a zero-length EOF response.
        image = bytes(range(256))*2
        p = Path(self.temp) / "long-original-firmware-name.bin"
        p.write_bytes(image)
        offsets, received, begins = [], bytearray(), []
        def on_begin(e):
            path = e.request.image_file_remote_path
            begins.append(path.path.decode())
            if len(begins) == 1:
                return F.BeginFirmwareUpdate.Response(error=0)
            self.peer.mode = P.NodeStatus().MODE_SOFTWARE_UPDATE
            def request(offset):
                def response(ev):
                    self.assertIsNotNone(ev)
                    self.assertEqual(ev.response.error.value, 0)
                    block = bytes(ev.response.data)
                    if len(offsets) != 1:
                        received.extend(block)
                    offsets.append(offset)
                    if len(offsets) == 1:
                        request(0)  # simulate losing the first response
                    elif block:
                        request(offset+len(block))
                    else:
                        self.peer.mode = 0
                        self.info.software_version.optional_field_flags = 2
                        self.info.software_version.image_crc = 0x1234
                self.peer.request(F.Read.Request(offset=offset, path=path), 120, response)
            self.peer.defer(0.01, lambda: request(0))
            return F.BeginFirmwareUpdate.Response(error=0)

        # pydronecan requires a service response to be returned; drop only the first
        # response in the test driver, below the DroneCAN transport.
        import dronecan.transport as transport
        sender = self.peer._can_driver.send_frame
        def drop_first_reply(frame):
            t = transport.Transfer()
            t.message_id = frame.id
            if len(begins) == 1 and t.service_not_message and not t.request_not_response and t.data_type_id == F.BeginFirmwareUpdate.default_dtid:
                return
            sender(frame)
        self.peer._can_driver.send_frame = drop_first_reply
        self.peer.add_handler(F.BeginFirmwareUpdate, on_begin)
        self.begin_peer()
        r = self.run_cli("flash", firmware=p, sha256=None, expect_crc="0000000000001234", timeout=10)
        self.assertTrue(r["image_identity_verified"])
        self.assertEqual(r["bytes_served"], len(image))
        self.assertEqual((len(begins), len(begins[0])), (2, 7))
        self.assertEqual(offsets, [0, 0, 256, 512])
        self.assertEqual(received, image)


if __name__ == "__main__":
    unittest.main()

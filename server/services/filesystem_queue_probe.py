"""Exercise the Windows offline package's broker without touching its queues."""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from kombu import Connection


def verify_filesystem_broker():
    with TemporaryDirectory(prefix="vpvision-broker-probe-") as directory:
        root = Path(directory)
        queue_dir, processed_dir = root/"queue", root/"processed"
        queue_dir.mkdir()
        processed_dir.mkdir()
        probe = {"probe": uuid4().hex}
        with Connection("filesystem://", transport_options={
            "data_folder_in": str(queue_dir), "data_folder_out": str(queue_dir),
            "processed_folder": str(processed_dir), "control_folder": str(root/"control"),
            "store_processed": True,
        }) as connection:
            with connection.SimpleQueue("vpvision-offline-smoke") as queue:
                queue.put(probe)
                message = queue.get(timeout=5)
                if message.payload != probe:
                    raise RuntimeError("Filesystem broker did not return the published message")
                message.ack()


if __name__ == "__main__":
    verify_filesystem_broker()
    print("filesystem broker publish/consume OK")

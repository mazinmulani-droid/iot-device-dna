"""Create the schema, register the 24 devices and store their Device DNA baselines.

    python -m scripts.init_db            # create tables if missing, (re)load fingerprints
    python -m scripts.init_db --reset    # drop everything first (wipes history)
"""
import argparse

from sqlalchemy import inspect, select

from dna.db.models import Base, Device, Fingerprint
from dna.db.session import engine, ping, session_scope
from dna.detectors import Bundle
from dna.simulation import sim

LOCATIONS = {
    "TempHumidity": ["Lab-101", "Lab-102", "Server room", "Library"],
    "SmartPlug": ["Lab-101", "Staff room", "Workshop", "Seminar hall"],
    "IPCamera": ["Main gate", "Corridor A", "Parking", "Lobby"],
    "SmartLock": ["Main gate", "Server room", "Store room", "Lab-102"],
    "SmartBulb": ["Corridor A", "Library", "Seminar hall", "Lobby"],
    "MotionSensor": ["Corridor A", "Library", "Lab-101", "Lobby"],
}


def device_registry():
    for tname, p in sim.TYPES.items():
        for i in range(sim.N_PER_TYPE):
            yield f"{sim.PREFIX[tname]}-{i + 1:02d}", tname, LOCATIONS[tname][i], p["crit"]


def main(reset=False):
    print("Database:", ping().split(",")[0])
    eng = engine()
    if reset:
        Base.metadata.drop_all(eng)
        print("Dropped all tables.")
    Base.metadata.create_all(eng)
    if eng.dialect.name == "postgresql":
        # Hosted Postgres such as Supabase exposes the public schema over its REST API. Row-level
        # security with no policies blocks those API roles; the app connects as the table owner.
        from sqlalchemy import text
        with eng.begin() as c:
            for t in Base.metadata.tables:
                c.execute(text(f'alter table "{t}" enable row level security'))
    print("Tables:", ", ".join(sorted(inspect(eng).get_table_names())))

    with session_scope() as s:
        existing_devs = set(s.scalars(select(Device.device_id)).all())
        for dev, tname, loc, crit in device_registry():
            if dev not in existing_devs:
                s.add(Device(device_id=dev, device_type=tname, location=loc, criticality=crit))
        s.flush()
        have = set(s.scalars(select(Fingerprint.device_id)).all())
        if any(dev not in have for dev, *_ in device_registry()):
            bundle = Bundle.load()
            for dev, b in bundle.devices.items():
                if dev in have:      # keep existing (possibly retrained) baselines
                    continue
                s.add(Fingerprint(device_id=dev, model_version=b.version, mu=b.mu.tolist(),
                                  icov=b.icov.tolist(),
                                  profile=bundle.class_profile[b.device_type], n_windows=8640,
                                  reason="initial training", active=True))
    with session_scope() as s:
        n_dev = len(s.scalars(select(Device)).all())
        n_fp = len(s.scalars(select(Fingerprint).where(Fingerprint.active)).all())
    print(f"Registered devices: {n_dev}   active fingerprints: {n_fp}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    main(ap.parse_args().reset)

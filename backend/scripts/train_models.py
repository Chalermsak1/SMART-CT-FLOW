"""Train the quantile gradient-boosting duration model (P50/P80/P90) on synthetic data and report holdout
metrics against the transparent baseline. Optionally register + activate it in the database.

    python scripts/train_models.py                     # train + evaluate only (nothing saved)
    python scripts/train_models.py --samples 8000 --save --activate

The model is trained on SYNTHETIC data. It is not clinically validated.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import _bootstrap  # noqa: F401


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--algorithm", default="sklearn_hgb", choices=["sklearn_hgb", "catboost"])
    ap.add_argument("--samples", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--operational", action="store_true", help="add completed sessions from the database")
    ap.add_argument("--save", action="store_true", help="save the artifact and register a ModelVersion row")
    ap.add_argument("--activate", action="store_true", help="make it the active model (implies --save)")
    args = ap.parse_args()

    import numpy as np
    from sqlalchemy import select

    from app.ai.duration import save_model, train_duration_model
    from app.ai.training import operational_dataset, synthetic_dataset
    from app.core.config import get_settings
    from app.database.base import Base
    from app.database.session import SessionLocal, get_engine
    from app.models import ModelVersion

    xs, ys = synthetic_dataset(args.samples, args.seed)
    n_ops = 0
    if args.operational:
        if get_engine().dialect.name == "sqlite":
            Base.metadata.create_all(get_engine())
        with SessionLocal() as db:
            ox, oy = operational_dataset(db)
        n_ops = len(ox)
        if n_ops:
            xs, ys = xs + ox, np.concatenate([ys, oy])
    model, metrics = train_duration_model(xs, ys, algorithm=args.algorithm, seed=args.seed)
    print(json.dumps({"rows": len(xs), "operational_rows": n_ops, **metrics}, indent=2, default=str))

    if args.save or args.activate:
        if get_engine().dialect.name == "sqlite":
            Base.metadata.create_all(get_engine())
        with SessionLocal() as db:
            n = len(db.scalars(select(ModelVersion).where(ModelVersion.name == "duration")).all())
            version = f"v{n + 1}"
            path = Path(get_settings().model_dir) / f"duration_{args.algorithm}_{version}.joblib"
            save_model(model, path)
            if args.activate:
                db.query(ModelVersion).filter(ModelVersion.name == "duration").update({"is_active": False})
            db.add(ModelVersion(name="duration", version=version, algorithm=args.algorithm, n_train=metrics["n_train"],
                                n_test=metrics["n_test"], metrics=metrics, artifact_path=str(path),
                                is_active=bool(args.activate),
                                params={"samples": args.samples, "seed": args.seed, "operational_rows": n_ops}))
            db.commit()
        print(f"saved {path}{' (active — restart the API or call /api/v1/ai/models/{id}/activate)' if args.activate else ''}")


if __name__ == "__main__":
    main()

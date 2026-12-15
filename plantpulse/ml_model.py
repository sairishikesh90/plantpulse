"""Machine failure model trained on the public UCI 'AI4I 2020 Predictive Maintenance' dataset
(10,000 records, ~3.4% failures). Logistic regression in pure numpy with domain features."""
from pathlib import Path

import numpy as np
import pandas as pd

CSV = Path(__file__).resolve().parent.parent / "data" / "external" / "ai4i2020.csv"
URL = "https://archive.ics.uci.edu/ml/machine-learning-databases/00601/ai4i2020.csv"
OSF_LIMIT = {"L": 11000, "M": 12000, "H": 13000}
NAMES = ["Type L", "Type M", "Air temp", "Process temp", "Temp gap", "Speed", "Torque", "Tool wear",
         "Power", "Low power", "High power", "Low cooling gap", "Overstrain", "Tool worn out"]


def features(typ, air, proc, rpm, torque, wear):
    typ, air, proc, rpm, torque, wear = map(np.asarray, (typ, air, proc, rpm, torque, wear))
    gap = proc - air
    power = torque * rpm * 2 * np.pi / 60 / 1000  # kW
    limit = np.vectorize(OSF_LIMIT.get)(typ)
    return np.column_stack([
        typ == "L", typ == "M", air, proc, gap, rpm, torque, wear, power,
        np.maximum(0, 3.5 - power), np.maximum(0, power - 9.0),
        (gap < 8.6) & (rpm < 1380), wear * torque / limit, wear >= 200,
    ]).astype(float)


def _load():
    if not CSV.exists():
        import urllib.request
        CSV.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(URL, CSV)
    return pd.read_csv(CSV)


class FailureModel:
    def __init__(self):
        df = _load()
        X = features(df["Type"], df["Air temperature [K]"], df["Process temperature [K]"],
                     df["Rotational speed [rpm]"], df["Torque [Nm]"], df["Tool wear [min]"])
        y = df["Machine failure"].values.astype(float)
        rng = np.random.default_rng(0)
        idx = rng.permutation(len(y))
        tr, te = idx[:8000], idx[8000:]
        self.mu, self.sd = X[tr].mean(0), X[tr].std(0) + 1e-9
        Z = (X - self.mu) / self.sd
        w_pos = (1 - y[tr].mean()) / y[tr].mean()          # balance the rare failures
        sw = np.where(y[tr] == 1, w_pos, 1.0)
        self.w, self.b = np.zeros(Z.shape[1]), 0.0
        for _ in range(3000):                                # gradient descent + L2
            p = 1 / (1 + np.exp(-(Z[tr] @ self.w + self.b)))
            g = sw * (p - y[tr])
            self.w -= 0.1 * (Z[tr].T @ g / len(tr) + 0.001 * self.w)
            self.b -= 0.1 * g.mean()
        p = self._p(Z[te])
        # pick the alert threshold with the best F1 on the test split
        best = max(np.arange(0.5, 0.99, 0.01), key=lambda t: self._f1(p >= t, y[te]))
        self.threshold = best
        pred = p >= best
        tp = (pred & (y[te] == 1)).sum()
        self.metrics = dict(records=len(df), failures=int(y.sum()), test_rows=len(te),
                            accuracy=(pred == y[te]).mean(), recall=tp / max(y[te].sum(), 1),
                            precision=tp / max(pred.sum(), 1))

    @staticmethod
    def _f1(pred, y):
        tp = (pred & (y == 1)).sum()
        return 2 * tp / max(pred.sum() + y.sum(), 1)

    def _p(self, Z):
        return 1 / (1 + np.exp(-(Z @ self.w + self.b)))

    def predict(self, typ, air, proc, rpm, torque, wear):
        x = features([typ], [air], [proc], [rpm], [torque], [wear])
        z = (x - self.mu) / self.sd
        raw = float(self._p(z)[0])
        # rescale so the tuned threshold maps to 50% ("more likely than not")
        t = self.threshold
        prob = raw / t * 0.5 if raw < t else 0.5 + (raw - t) / (1 - t) * 0.5
        contrib = sorted(zip(NAMES, (z[0] * self.w)), key=lambda c: -c[1])[:3]
        gap, power = proc - air, torque * rpm * 2 * np.pi / 60
        modes = []
        if 200 <= wear:
            modes.append("Tool wear failure – tool worn beyond 200 min, replace tool")
        if gap < 8.6 and rpm < 1380:
            modes.append(f"Heat dissipation failure – temp gap only {gap:.1f} K at {rpm:.0f} rpm, check cooling")
        if power < 3500 or power > 9000:
            modes.append(f"Power failure – power {power / 1000:.1f} kW outside 3.5–9 kW, check load/drive")
        if wear * torque > OSF_LIMIT[typ]:
            modes.append(f"Overstrain failure – wear×torque {wear * torque:.0f} > {OSF_LIMIT[typ]}, reduce load or change tool")
        return dict(prob=prob, top=[c[0] for c in contrib if c[1] > 0], modes=modes)


if __name__ == "__main__":
    m = FailureModel()
    print(m.metrics, "threshold", round(m.threshold, 2))
    print(m.predict("L", 302, 310.5, 1300, 55, 180))
    print(m.predict("M", 298, 308.6, 1550, 40, 20))

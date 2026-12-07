"""Direct forecasts in THB with a purged chronological holdout and baseline gate."""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

FEATURES = ["r1","r2","r5","r10","r21","r63","vol5","vol21","vol63","ma5","ma21","ma63"]
HORIZONS = {
    "รายวัน": list(range(1, 15)),
    "รายสัปดาห์": [5 * i for i in range(1, 9)],
    "รายเดือน": [21 * i for i in range(1, 13)],
    "รายปี": [252, 504],
}


def features(close):
    s = close.astype(float).dropna().sort_index()
    returns = s.pct_change(fill_method=None)
    x = pd.DataFrame(index=s.index)
    for n in (1, 2, 5, 10, 21, 63):
        x[f"r{n}"] = s.pct_change(n, fill_method=None)
    for n in (5, 21, 63):
        x[f"vol{n}"] = returns.rolling(n).std()
        x[f"ma{n}"] = s / s.rolling(n).mean() - 1
    x["close"] = s
    return x.replace([np.inf, -np.inf], np.nan).dropna()


def forecast_all(close):
    x = features(close)
    if len(x) < 1400:
        raise ValueError("ต้องมีข้อมูลราคาปิดประมาณ 7 ปีขึ้นไปเพื่อประเมินพยากรณ์ระยะยาว")
    anchor = len(x)
    cut = int(anchor * .70)
    settings = dict(max_iter=95, max_leaf_nodes=7, learning_rate=.04,
                    l2_regularization=10, random_state=42, early_stopping=False)
    records = {}
    for horizon in sorted(set(sum(HORIZONS.values(), []))):
        # Target at origin t is the close at t+h. Purge h origins before test.
        target = x["close"].shift(-horizon) / x["close"] - 1
        train_idx = np.arange(0, cut - horizon)
        test_idx = np.arange(cut, anchor - horizon)
        if len(train_idx) < 400 or len(test_idx) < 50:
            raise ValueError(f"ข้อมูลทดสอบไม่พอสำหรับระยะ {horizon} วันซื้อขาย")
        model = HistGradientBoostingRegressor(**settings)
        model.fit(x.iloc[train_idx][FEATURES], target.iloc[train_idx])
        actual = x["close"].iloc[test_idx + horizon].to_numpy()
        base = x["close"].iloc[test_idx].to_numpy()
        raw = base * (1 + model.predict(x.iloc[test_idx][FEATURES]))
        model_mae = float(np.mean(np.abs(actual - raw)))
        naive_mae = float(np.mean(np.abs(actual - base)))
        # Select a constant-price baseline if the model fails on unseen time.
        use_model = model_mae < naive_mae
        evaluated = raw if use_model else base
        radius = float(np.quantile(np.abs(actual - evaluated), .8))
        updown = np.sign(evaluated - base) == np.sign(actual - base)
        direction_accuracy = float(np.mean(updown)) if use_model else float('nan')
        if use_model:
            model.fit(x.iloc[:anchor-horizon][FEATURES], target.iloc[:anchor-horizon])
            prediction = float(x["close"].iloc[-1] * (1 + model.predict(x.iloc[[-1]][FEATURES])[0]))
        else:
            prediction = float(x["close"].iloc[-1])
        records[horizon] = dict(horizon=horizon, expected=prediction,
                                low=max(0, prediction - radius), high=prediction + radius,
                                model_mae=model_mae, baseline_mae=naive_mae,
                                direction_accuracy=direction_accuracy,
                                use_model=use_model, test_n=len(test_idx))
    return {section: pd.DataFrame([records[h] for h in horizons]) for section, horizons in HORIZONS.items()}

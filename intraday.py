"""Short horizon projections from matched 5-minute gold and FX bars."""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

HORIZONS = {f"อีก {hours} ชั่วโมง": hours * 12 for hours in range(3, 25, 3)}


def short_forecast(gold: pd.Series, fx: pd.Series, factor: float) -> pd.DataFrame:
    gold = gold.sort_index().resample("5min").last().dropna()
    fx = fx.sort_index().resample("5min").last().ffill(limit=6)
    bars = pd.concat([gold.rename("gold"), fx.rename("fx")], axis=1).dropna()
    # Never project with a currency rate older than 30 min at an observed gold bar.
    price = bars.gold * bars.fx * factor
    if len(price) < 420:
        raise ValueError("ต้องมีข้อมูล 5 นาทีที่จับคู่กันอย่างน้อย 420 จุด")
    r = price.pct_change(fill_method=None)
    x = pd.DataFrame(index=price.index)
    for n in (1, 3, 6, 12, 24, 48):
        x[f"r{n}"] = price.pct_change(n, fill_method=None)
    for n in (6, 24, 48):
        x[f"vol{n}"] = r.rolling(n).std()
    x["price"] = price
    x = x.replace([np.inf, -np.inf], np.nan).dropna()
    fields = [c for c in x if c != "price"]
    cut = int(len(x) * .70)
    results = []
    for name, steps in HORIZONS.items():
        # Match the target by clock time. This permits a scheduled session break,
        # but rejects weekends or any target farther than 10 minutes away.
        target_times = x.index + pd.Timedelta(minutes=steps * 5)
        target_pos = x.index.searchsorted(target_times)
        in_bounds = target_pos < len(x)
        matched = np.zeros(len(x), dtype=bool)
        candidates = np.flatnonzero(in_bounds)
        gaps = x.index[target_pos[candidates]] - target_times[candidates]
        matched[candidates] = gaps <= pd.Timedelta(minutes=10)
        origins = np.flatnonzero(matched)
        train = origins[(origins < cut) & (target_pos[origins] < cut)]
        test = origins[origins >= cut]
        if len(train) < 200 or len(test) < 40:
            raise ValueError("ข้อมูลย้อนหลังระยะสั้นไม่พอสำหรับทดสอบโมเดล")
        y = pd.Series(np.nan, index=x.index)
        y.iloc[origins] = (x.price.iloc[target_pos[origins]].to_numpy() /
                           x.price.iloc[origins].to_numpy()) - 1
        model = HistGradientBoostingRegressor(max_iter=80,max_leaf_nodes=6,
                    learning_rate=.04,l2_regularization=10,random_state=42,early_stopping=False)
        model.fit(x.iloc[train][fields],y.iloc[train])
        base = x.price.iloc[test].to_numpy()
        actual = x.price.iloc[target_pos[test]].to_numpy()
        predicted = base * (1+model.predict(x.iloc[test][fields]))
        mae = float(np.mean(np.abs(predicted-actual)))
        baseline_mae = float(np.mean(np.abs(base-actual)))
        direction_accuracy = float(np.mean(np.sign(predicted-base)==np.sign(actual-base)))
        qualified = mae < baseline_mae and direction_accuracy >= .55
        model.fit(x.iloc[origins][fields], y.iloc[origins])
        current = float(x.price.iloc[-1])
        estimated = float(current*(1+model.predict(x.iloc[[-1]][fields])[0])) if qualified else current
        errors = np.abs((predicted if qualified else base)-actual)
        radius = float(np.quantile(errors,.8))
        results.append(dict(period=name,minutes=steps*5,expected=estimated,
              low=max(0,estimated-radius),high=estimated+radius,
              mae=mae,baseline_mae=baseline_mae,direction_accuracy=direction_accuracy,
              qualified=qualified,test_n=len(test),last_price=current,price_timestamp=x.index[-1]))
    return pd.DataFrame(results)

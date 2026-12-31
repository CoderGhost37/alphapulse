"""The close against the 52-week high for every session, into from_high.npy, for iteration 6."""
import numpy as np
import pandas as pd

D = np.load("/home/kushagra/.cache/today-v2/prep.npz", allow_pickle=False)
days = pd.DatetimeIndex(D["days"])
cols = list(D["cols"])
C = D["close"]
hlc = pd.read_parquet("/home/kushagra/.cache/today-v2/hlc.parquet")
wide = {k: hlc.pivot(index="day", columns="instrument_id", values=k).reindex(index=days, columns=cols).values for k in ("high", "close")}
H = np.fmax(wide["high"] * (C / wide["close"]), C)
top = pd.DataFrame(H).rolling(252, min_periods=200).max().values
np.save("/home/kushagra/.cache/today-v2/from_high.npy", (C / top - 1) * 100)

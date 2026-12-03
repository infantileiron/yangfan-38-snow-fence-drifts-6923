import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, Matern, WhiteKernel

from .survey import locations


def fit_surface(rows):
    # Meter-scale covariance is different across stake lines and behind the fence.
    kernel = ConstantKernel(1.0, "fixed") * Matern(
        length_scale=[19.0, 11.0], length_scale_bounds="fixed", nu=1.5,
    ) + WhiteKernel(noise_level=0.008, noise_level_bounds="fixed")
    return GaussianProcessRegressor(
        kernel=kernel, normalize_y=True, optimizer=None, alpha=1e-8,
    ).fit(locations(rows), [row["depth_cm"] for row in rows])


def predict_intervals(model, rows):
    means, deviation = model.predict(locations(rows), return_std=True)
    return zip(np.maximum(0, means), np.maximum(0, means - 1.96 * deviation),
               np.maximum(0, means + 1.96 * deviation))


def audit_surface(model, holdout, training):
    observations = np.asarray([row["depth_cm"] for row in holdout])
    intervals = np.asarray(list(predict_intervals(model, holdout)))
    mean_error = float(np.mean(np.abs(observations - intervals[:, 0])))
    cover = float(np.mean((intervals[:, 1] <= observations) & (observations <= intervals[:, 2])))
    baseline = float(np.mean(np.abs(observations - np.median([row["depth_cm"] for row in training]))))
    if baseline <= 1e-6 or mean_error > baseline * 0.90 or cover < 0.5:
        raise ValueError("按整样线盲测时，雪深曲面或区间覆盖未达门槛。请增加实测点。")
    return mean_error, baseline, cover

import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, Matern, WhiteKernel

from .survey import locations

#: 中心差分步长（米），用于求预测均值对下风坐标的局部梯度。
GRADIENT_EPS_M = 0.05


def fit_surface(rows):
    # Meter-scale covariance is different across stake lines and behind the fence.
    kernel = ConstantKernel(1.0, "fixed") * Matern(
        length_scale=[19.0, 11.0], length_scale_bounds="fixed", nu=1.5,
    ) + WhiteKernel(noise_level=0.008, noise_level_bounds="fixed")
    return GaussianProcessRegressor(
        kernel=kernel, normalize_y=True, optimizer=None, alpha=1e-8,
    ).fit(locations(rows), [row["depth_cm"] for row in rows])


def mean_downwind_gradient(model, x):
    """预测雪深均值对下风向坐标的梯度（cm/m），中心差分。"""
    x_plus = x.copy()
    x_minus = x.copy()
    x_plus[:, 1] += GRADIENT_EPS_M
    x_minus[:, 1] -= GRADIENT_EPS_M
    return (model.predict(x_plus) - model.predict(x_minus)) / (2.0 * GRADIENT_EPS_M)


def predict_bands(model, rows, offset_std=None):
    """返回逐点 (截断均值, 95% 下界, 95% 上界, 偏移贡献的 95% 半宽 cm)。

    固定桩位的下风坐标带有同台仪器共用偏移的估计误差 ``offset_std``（米，
    1σ）。按一阶误差传播，偏移造成的深度标准差为
    ``|∂μ/∂downwind| · offset_std``（cm），与 GP 后验标准差平方合成后再
    取 μ ± 1.96σ；雪深区间仍截断非负。
    """
    x = np.asarray(locations(rows), dtype=float)
    means, deviation = model.predict(x, return_std=True)
    offset_half = np.zeros(len(rows), dtype=float)
    if offset_std is not None:
        std_m = np.asarray(offset_std, dtype=float)
        if std_m.shape != (len(rows),):
            std_m = np.broadcast_to(std_m, len(rows))
        if np.any(std_m > 0):
            gradient = mean_downwind_gradient(model, x)
            offset_sd_cm = np.abs(gradient) * std_m
            deviation = np.sqrt(deviation ** 2 + offset_sd_cm ** 2)
            offset_half = 1.96 * offset_sd_cm
    estimated = np.maximum(0, means)
    lower = np.maximum(0, means - 1.96 * deviation)
    upper = np.maximum(0, means + 1.96 * deviation)
    return list(zip(estimated, lower, upper, offset_half))


def predict_intervals(model, rows, offset_std=None):
    return [(estimated, lower, upper)
            for estimated, lower, upper, _ in predict_bands(model, rows, offset_std)]


def audit_surface(model, holdout, training, offset_std=None):
    observations = np.asarray([row["depth_cm"] for row in holdout])
    intervals = np.asarray(list(predict_intervals(model, holdout, offset_std)))
    mean_error = float(np.mean(np.abs(observations - intervals[:, 0])))
    cover = float(np.mean((intervals[:, 1] <= observations) & (observations <= intervals[:, 2])))
    baseline = float(np.mean(np.abs(observations - np.median([row["depth_cm"] for row in training]))))
    if baseline <= 1e-6 or mean_error > baseline * 0.90 or cover < 0.5:
        raise ValueError("按整样线盲测时，雪深曲面或区间覆盖未达门槛。请增加实测点。")
    return mean_error, baseline, cover

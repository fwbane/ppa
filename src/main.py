"""Module docstring."""

from .common import get_logger

logger = get_logger(__name__)


def linear_model(
    xs: list[float], coefficients: list[float], biases: list[float]
) -> float:
    """
    Implement a 1-D linear model.

    Args:
        xs (list[float]): a list of input variables.
        coefficients (list[float]): a list of coefficients.
        biases (list[float]): a list of biases.

    Return:
        float: the output of a linear model.

    """
    return sum(
        [x * coeff + bias for x, coeff, bias in zip(xs, coefficients, biases)]
    )


if __name__ == "__main__":
    logger.info(
        linear_model(xs=[2.3, 1.3], coefficients=[1.7, 1.2], biases=[0.0, 0.0])
    )

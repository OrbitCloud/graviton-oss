import warnings

import pytest
from pydantic import BaseModel, ValidationError

from orbitcloud_graviton.pulumi_lib import TimeFromNow


def test_time_from_now_schema_builds_without_deprecation_warning():
    # Building the core schema must not use pydantic-core's deprecated `field_name` argument.
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)

        class Model(BaseModel):
            expires_after: TimeFromNow

    expires_after = Model.model_validate({"expires_after": "6M"}).expires_after
    assert isinstance(expires_after, TimeFromNow)
    assert expires_after == "6M"
    assert expires_after.months == 6


def test_time_from_now_field_validation_error():
    class Model(BaseModel):
        expires_after: TimeFromNow

    with pytest.raises(ValidationError) as exc_info:
        Model.model_validate({"expires_after": "6x"})

    [error] = exc_info.value.errors()
    assert error["loc"] == ("expires_after",)
    assert error["type"] == "value_error"
    assert error["msg"].startswith("Value error, Invalid token: 6x allowed literals: ")

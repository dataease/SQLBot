from urllib.parse import unquote_plus

from fastapi import HTTPException

from common.audit.schemas.request_context import RequestContext
from common.utils.locale import I18n

i18n = I18n()


def restricted_parameter_error(key: str) -> HTTPException:
    try:
        request = RequestContext.get_request()
    except RuntimeError:
        request = None
    translate = i18n(request)
    return HTTPException(
        status_code=500,
        detail=translate("i18n_ds_restricted_extra_param", parameter=unquote_plus(key)),
    )

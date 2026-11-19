"""Public DART corporate facts, verified by a full business registration number."""
import re

from .core import Unavailable, digits, record, require

FIELDS = ("corp_code", "corp_name", "corp_name_eng", "stock_name", "stock_code", "corp_cls",
          "jurir_no", "bizr_no", "adres", "hm_url", "induty_code", "est_dt", "acc_mt")


async def verified_profile(ctx, key, http):
    company = ctx["company"]
    code = str(require((ctx.get("existing") or {}).get("dart_corp_code") or company.get("dartCorpCode"),
                       "dartCorpCode required"))
    business = digits(company.get("bizNo"))
    if not re.fullmatch(r"\d{8}", code) or not re.fullmatch(r"\d{10}", business):
        raise Unavailable("identity_unconfirmed", "Full DART code and business number required")
    profile = await http.get("https://opendart.fss.or.kr/api/company.json",
                             params={"crtfc_key": key, "corp_code": code})
    if profile.get("status") != "000":
        raise Unavailable("upstream_error", "DART company status=" + str(profile.get("status", ""))[:10])
    if (profile.get("corp_code") != code or digits(profile.get("bizr_no")) != business
            or not re.fullmatch(r"\d{13}", str(profile.get("jurir_no", "")))):
        raise Unavailable("identity_unconfirmed", "DART corporate registry identity must match")
    return profile


async def fetch(ctx, options, key, http):
    profile = await verified_profile(ctx, key, http)
    data = {field: profile[field] for field in FIELDS if field in profile}
    data.update(scope="legal_entity", source_date_status="not_provided_by_company_api")
    return [record("DART 기업개황", "https://opendart.fss.or.kr/api/company.json?corp_code=" + profile["corp_code"],
                   "\n".join(f"{k}: {v}" for k, v in data.items() if v),
                   as_of=None, identity="verified", data=data)]

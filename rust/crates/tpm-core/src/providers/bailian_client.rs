#![forbid(unsafe_code)]

//! Stateful HTTP client for Alibaba Cloud Bailian Token Plan & Coding Plan.

use std::cell::RefCell;
use std::collections::HashMap;
use std::time::Instant;

use chrono::{DateTime, Utc};
use serde_json::{json, Value};

use crate::http::{
    parse_and_validate_http_url, send_with_keepalive_retry, HttpError, HttpRequest, HttpTransport,
};
use crate::providers::bailian::{
    classify_bailian_gateway_response, classify_bailian_pop_response, parse_coding_plan_snapshot,
    parse_token_plan_windows, token_plan_spec_suffix, GatewayResponseOutcome,
    CODING_PLAN_COMMODITY_CODE, CODING_PLAN_USAGE_API, TOKEN_PLAN_SUBSCRIPTION_API,
    TOKEN_PLAN_USAGE_API,
};
use crate::providers::common::{is_permission_denied_auth_error, query_two_plans};
use crate::providers::models::{
    Credentials, ErrorCategory, ProviderErrorDetail, ProviderResult, UsageSnapshot,
    DEFAULT_ABSENT_PLAN_TTL_SECS,
};
use crate::providers::signing::{
    console_gateway, model_studio_host, rfc3986_encode, sign_aliyun_acs3_request,
    ALIYUN_CONSOLE_GATEWAY_PRODUCT, ALIYUN_OFFICIAL_HOSTS, ALIYUN_TOKEN_ACTION,
    ALIYUN_TOKEN_API_VERSION, ALIYUN_TOKEN_PATH,
};

const TOKEN_TTL_SECS: f64 = 1800.0;
const SPEC_CODE_TTL_SECS: f64 = 3600.0;

fn reject_unofficial_host(url: &str) -> ProviderResult<()> {
    let parsed = parse_and_validate_http_url(url, false)
        .map_err(|_| ProviderErrorDetail::provider("拒绝访问非官方地址"))?;
    if !parsed.is_https
        || !ALIYUN_OFFICIAL_HOSTS
            .iter()
            .any(|h| h.eq_ignore_ascii_case(&parsed.host))
    {
        return Err(ProviderErrorDetail::provider("拒绝访问非官方地址"));
    }
    Ok(())
}

fn form_urlencode(pairs: &[(&str, &str)]) -> Vec<u8> {
    pairs
        .iter()
        .map(|(k, v)| format!("{}={}", rfc3986_encode(k), rfc3986_encode(v)))
        .collect::<Vec<_>>()
        .join("&")
        .into_bytes()
}

struct BailianRuntimeState {
    token: Option<(String, f64)>,
    spec_suffix_cache: Option<(String, f64)>,
}

pub struct BailianClient<T: HttpTransport> {
    region: String,
    credentials: Credentials,
    transport: T,
    state: RefCell<BailianRuntimeState>,
    absent_plans: HashMap<String, f64>,
    started_at: Instant,
}

impl<T: HttpTransport> BailianClient<T> {
    pub fn new(region: impl Into<String>, credentials: Credentials, transport: T) -> Self {
        Self {
            region: region.into(),
            credentials,
            transport,
            state: RefCell::new(BailianRuntimeState {
                token: None,
                spec_suffix_cache: None,
            }),
            absent_plans: HashMap::new(),
            started_at: Instant::now(),
        }
    }

    pub fn clear_absent_plan_cache(&mut self) {
        self.absent_plans.clear();
    }

    fn clear_token(&self) {
        self.state.borrow_mut().token = None;
    }

    fn ensure_token(&self, now: DateTime<Utc>) -> ProviderResult<String> {
        let now_mono = self.started_at.elapsed().as_secs_f64();
        if let Some((ref tok, fetched)) = self.state.borrow().token {
            if (now_mono - fetched) < TOKEN_TTL_SECS {
                return Ok(tok.clone());
            }
        }
        let fetched = self.fetch_token(now)?;
        self.state.borrow_mut().token = Some((fetched.clone(), now_mono));
        Ok(fetched)
    }

    fn fetch_token(&self, now: DateTime<Utc>) -> ProviderResult<String> {
        let host = model_studio_host(&self.region)?;
        let mut build_err: Option<ProviderErrorDetail> = None;
        let resp = send_with_keepalive_retry(&self.transport, 2, || {
            let nonce = uuid::Uuid::new_v4().to_string();
            let signed = match sign_aliyun_acs3_request(
                &self.credentials.access_key_id,
                &self.credentials.secret_access_key,
                host,
                ALIYUN_TOKEN_PATH,
                ALIYUN_TOKEN_ACTION,
                ALIYUN_TOKEN_API_VERSION,
                b"",
                "",
                "POST",
                None,
                now,
                &nonce,
            ) {
                Ok(s) => s,
                Err(e) => {
                    build_err = Some(e);
                    return Err(HttpError::InvalidUrl("signing failed".to_string()));
                }
            };
            if let Err(e) = reject_unofficial_host(&signed.url) {
                build_err = Some(e);
                return Err(HttpError::InvalidUrl("unofficial host".to_string()));
            }
            let mut req = HttpRequest::post(signed.url, signed.body).with_headers(signed.headers);
            req.headers
                .push(("Accept".to_string(), "application/json".to_string()));
            Ok(req)
        })
        .map_err(|err| {
            if let Some(preserved) = build_err.take() {
                return preserved;
            }
            match err {
                HttpError::InvalidHeader(_) => {
                    ProviderErrorDetail::configuration("凭据或请求头包含无效字符，请检查配置后重试")
                }
                _ => ProviderErrorDetail::network("无法连接阿里云百炼，请检查网络或代理"),
            }
        })?;
        let body = classify_bailian_pop_response(&resp, now)?;
        let tok = body
            .as_object()
            .and_then(|o| o.get("cliAccessToken"))
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| ProviderErrorDetail::parse("令牌接口未返回有效的访问令牌"))?;
        Ok(tok.to_string())
    }

    fn gateway_call(
        &self,
        api: &str,
        data: Value,
        token: &str,
        now: DateTime<Utc>,
    ) -> ProviderResult<GatewayResponseOutcome> {
        let (action, gateway) = console_gateway(&self.region)?;
        let url = format!(
            "{gateway}?action={}&product={}&api={}",
            rfc3986_encode(action),
            rfc3986_encode(ALIYUN_CONSOLE_GATEWAY_PRODUCT),
            rfc3986_encode(api),
        );
        reject_unofficial_host(&url)?;

        let mut data_map = data.as_object().cloned().unwrap_or_default();
        data_map.insert(
            "cornerstoneParam".to_string(),
            json!({
                "protocol": "V2",
                "console": "ONE_CONSOLE",
                "productCode": "p_efm",
                "switchUserType": 3,
                "consoleSite": "BAILIAN_ALIYUN",
            }),
        );
        let payload_str = serde_json::to_string(&json!({
            "Api": api,
            "V": "1.0",
            "Data": Value::Object(data_map),
        }))
        .map_err(|e| ProviderErrorDetail::parse(e.to_string()))?;
        let body = form_urlencode(&[("params", &payload_str), ("region", &self.region)]);
        let resp = send_with_keepalive_retry(&self.transport, 2, || {
            Ok(HttpRequest::post(url.clone(), body.clone())
                .with_header("Accept", "*/*")
                .with_header("Content-Type", "application/x-www-form-urlencoded")
                .with_header("Authorization", format!("Bearer {token}")))
        })
        .map_err(|_| ProviderErrorDetail::network("无法连接阿里云百炼，请检查网络或代理"))?;
        classify_bailian_gateway_response(&resp, now)
    }

    fn console_call(&self, api: &str, data: Value, now: DateTime<Utc>) -> ProviderResult<Value> {
        let tok = self.ensure_token(now)?;
        match self.gateway_call(api, data.clone(), &tok, now) {
            Ok(GatewayResponseOutcome::Payload(val)) => return Ok(val),
            Ok(GatewayResponseOutcome::TokenExpired) => {}
            Err(err) => {
                if err.category == ErrorCategory::Authentication
                    && !is_permission_denied_auth_error(&err)
                {
                    self.clear_token();
                }
                return Err(err);
            }
        }
        self.clear_token();
        let fresh = self.ensure_token(now)?;
        match self.gateway_call(api, data, &fresh, now) {
            Ok(GatewayResponseOutcome::Payload(val)) => Ok(val),
            Ok(GatewayResponseOutcome::TokenExpired) => {
                self.clear_token();
                Err(ProviderErrorDetail::authentication(
                    "阿里云百炼控制台会话无效，请检查 AK/SK 及其权限",
                ))
            }
            Err(err) => {
                if err.category == ErrorCategory::Authentication
                    && !is_permission_denied_auth_error(&err)
                {
                    self.clear_token();
                }
                Err(err)
            }
        }
    }

    fn fetch_spec_suffix(&self, now: DateTime<Utc>, now_mono: f64) -> String {
        match self.console_call(
            TOKEN_PLAN_SUBSCRIPTION_API,
            serde_json::Value::Object(serde_json::Map::new()),
            now,
        ) {
            Ok(sub) => {
                let s = token_plan_spec_suffix(&sub);
                self.state.borrow_mut().spec_suffix_cache = Some((s.clone(), now_mono));
                s
            }
            Err(_) => String::new(),
        }
    }

    fn query_token_plan(&self, now: DateTime<Utc>) -> ProviderResult<Option<UsageSnapshot>> {
        let usage = self.console_call(
            TOKEN_PLAN_USAGE_API,
            serde_json::Value::Object(serde_json::Map::new()),
            now,
        )?;
        let windows = parse_token_plan_windows(&usage)?;
        if windows.is_empty() {
            return Ok(None);
        }
        let now_mono = self.started_at.elapsed().as_secs_f64();
        let cached_suffix = self
            .state
            .borrow()
            .spec_suffix_cache
            .as_ref()
            .and_then(|(s, ts)| {
                if (now_mono - ts) < SPEC_CODE_TTL_SECS {
                    Some(s.clone())
                } else {
                    None
                }
            });
        let suffix = cached_suffix.unwrap_or_else(|| self.fetch_spec_suffix(now, now_mono));
        UsageSnapshot::new(
            "token_plan",
            Some(format!("Token Plan 个人版{suffix}")),
            now,
            windows,
        )
        .map(Some)
    }

    fn query_coding_plan(&self, now: DateTime<Utc>) -> ProviderResult<Option<UsageSnapshot>> {
        let payload = self.console_call(
            CODING_PLAN_USAGE_API,
            json!({
                "queryCodingPlanInstanceInfoRequest": {
                    "commodityCode": CODING_PLAN_COMMODITY_CODE,
                    "onlyLatestOne": true,
                }
            }),
            now,
        )?;
        parse_coding_plan_snapshot(&payload, now)
    }

    pub fn query(&self, now: DateTime<Utc>) -> ProviderResult<UsageSnapshot> {
        let res = (|| -> ProviderResult<UsageSnapshot> {
            if let Some(tp) = self.query_token_plan(now)? {
                return Ok(tp);
            }
            self.query_coding_plan(now)?.ok_or_else(|| {
                ProviderErrorDetail::no_active_plan(
                    "未找到有效的百炼 Token Plan 或 Coding Plan 订阅",
                )
            })
        })();
        if let Err(ref err) = res {
            if err.category == ErrorCategory::Authentication {
                self.clear_token();
            }
        }
        res
    }

    pub fn query_all(
        &mut self,
        plan_scope: &str,
        force_refresh: bool,
        now: DateTime<Utc>,
    ) -> ProviderResult<Vec<UsageSnapshot>> {
        if force_refresh {
            self.clear_absent_plan_cache();
        }
        let res = match plan_scope {
            "token_plan" => self.query_token_plan(now)?.map(|s| vec![s]).ok_or_else(|| {
                ProviderErrorDetail::no_active_plan("未找到有效的百炼 Token Plan 订阅")
            }),
            "coding_plan" => self
                .query_coding_plan(now)?
                .map(|s| vec![s])
                .ok_or_else(|| {
                    ProviderErrorDetail::no_active_plan("未找到有效的百炼 Coding Plan 订阅")
                }),
            "all" => {
                let now_mono = self.started_at.elapsed().as_secs_f64();
                let mut absent = std::mem::take(&mut self.absent_plans);
                let out = query_two_plans(
                    || self.query_token_plan(now),
                    || self.query_coding_plan(now),
                    "Token Plan",
                    "Coding Plan",
                    "未找到有效的百炼 Token Plan 或 Coding Plan 订阅",
                    Some(&mut absent),
                    DEFAULT_ABSENT_PLAN_TTL_SECS,
                    now_mono,
                );
                self.absent_plans = absent;
                out
            }
            other => Err(ProviderErrorDetail::configuration(format!(
                "阿里云百炼不支持套餐范围：{other}"
            ))),
        };
        if let Err(ref err) = res {
            if err.category == ErrorCategory::Authentication {
                self.clear_token();
            }
        }
        res
    }
}

#![forbid(unsafe_code)]

//! URL-scoped `models.json` cache reader/writer with 24h soft stale flag
//! (reuses `schema::hookup::ModelsCacheFile` and `atomic_io`).

use std::path::Path;
use std::time::Duration;

use crate::atomic_io::{
    atomic_write_bytes, guard_safe_config_path, read_file_bounded, with_external_config_lock,
    MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::catalog::CATALOG_MAX_MODELS;
use crate::hookup::catalog_parse::{is_valid_model_id, ModelListSource};
use crate::schema::config::SCHEMA_VERSION;
use crate::schema::hookup::{ModelCatalogEntry, ModelCatalogUrlBucket, ModelsCacheFile};

pub const CATALOG_CACHE_STALE_SECS: f64 = 86_400.0;
const MAX_URLS_PER_PROVIDER: usize = 16;

#[derive(Debug, Clone, PartialEq)]
pub struct CachedModelsSnapshot {
    pub ids: Vec<String>,
    pub fetched_at: Option<f64>,
    pub is_stale: bool,
    pub source_badge: &'static str,
}

fn is_openai_scope(scope: &str) -> bool {
    matches!(scope, "codex" | "openai")
}

fn validate_cache_url_key(url_key: &str) -> CoreResult<()> {
    if url_key.is_empty() {
        return Ok(());
    }
    if url_key.chars().any(|c| {
        matches!(c, '@' | '?' | '#') || c.is_whitespace() || (c as u32) < 32 || (c as u32) == 127
    }) {
        return Err(CoreError::Validation(
            "模型缓存地址键包含非法字符".to_string(),
        ));
    }
    Ok(())
}

pub fn load_models_cache(
    data_dir: &Path,
    provider: &str,
    scope: &str,
    url_key: &str,
    now_secs: f64,
) -> CoreResult<CachedModelsSnapshot> {
    validate_cache_url_key(url_key)?;
    let path = data_dir.join("models.json");
    guard_safe_config_path(&path)?;
    if !path.exists() {
        return Ok(CachedModelsSnapshot {
            ids: Vec::new(),
            fetched_at: None,
            is_stale: false,
            source_badge: ModelListSource::Empty.badge_label(),
        });
    }
    let raw = read_file_bounded(&path, MAX_CONFIG_FILE_BYTES)?;
    let cache: ModelsCacheFile = serde_json::from_slice(&raw)
        .map_err(|_| CoreError::Validation("模型缓存文件格式无效".to_string()))?;
    if cache.schema_version != SCHEMA_VERSION {
        return Ok(CachedModelsSnapshot {
            ids: Vec::new(),
            fetched_at: None,
            is_stale: false,
            source_badge: ModelListSource::Empty.badge_label(),
        });
    }
    let map = if is_openai_scope(scope) {
        &cache.codex_providers
    } else {
        &cache.providers
    };
    let Some(entry) = map.get(provider) else {
        return Ok(CachedModelsSnapshot {
            ids: Vec::new(),
            fetched_at: None,
            is_stale: false,
            source_badge: ModelListSource::Empty.badge_label(),
        });
    };
    let (raw_ids, fetched_at) = if !url_key.is_empty() {
        if let Some(bucket) = entry.by_url.get(url_key) {
            (bucket.ids.as_slice(), bucket.fetched_at)
        } else if entry.url.as_deref() == Some(url_key) {
            (entry.ids.as_slice(), entry.fetched_at)
        } else {
            (&[][..], None)
        }
    } else {
        (entry.ids.as_slice(), entry.fetched_at)
    };
    let ids: Vec<String> = raw_ids
        .iter()
        .filter(|id| is_valid_model_id(id))
        .cloned()
        .collect();
    let is_stale = fetched_at.is_some_and(|ts| (now_secs - ts) > CATALOG_CACHE_STALE_SECS);
    let source_badge = if ids.is_empty() {
        ModelListSource::Empty.badge_label()
    } else {
        ModelListSource::LocalCache.badge_label()
    };
    Ok(CachedModelsSnapshot {
        ids,
        fetched_at,
        is_stale,
        source_badge,
    })
}

pub fn save_models_cache(
    data_dir: &Path,
    provider: &str,
    scope: &str,
    url_key: &str,
    ids: &[String],
    now_secs: f64,
) -> CoreResult<()> {
    validate_cache_url_key(url_key)?;
    let path = data_dir.join("models.json");
    let clean_ids: Vec<String> = ids
        .iter()
        .filter(|id| is_valid_model_id(id))
        .take(CATALOG_MAX_MODELS)
        .cloned()
        .collect();
    with_external_config_lock(data_dir, &path, Duration::from_secs(5), |_| {
        guard_safe_config_path(&path)?;
        let mut cache = if path.exists() {
            let raw = read_file_bounded(&path, MAX_CONFIG_FILE_BYTES)?;
            serde_json::from_slice::<ModelsCacheFile>(&raw).unwrap_or_default()
        } else {
            ModelsCacheFile::default()
        };
        cache.schema_version = SCHEMA_VERSION;
        let map = if is_openai_scope(scope) {
            &mut cache.codex_providers
        } else {
            &mut cache.providers
        };
        let entry = map
            .entry(provider.to_string())
            .or_insert_with(ModelCatalogEntry::default);
        if !url_key.is_empty() {
            entry.by_url.insert(
                url_key.to_string(),
                ModelCatalogUrlBucket {
                    ids: clean_ids.clone(),
                    fetched_at: Some(now_secs),
                    extra: Default::default(),
                },
            );
            while entry.by_url.len() > MAX_URLS_PER_PROVIDER {
                let oldest_key = entry
                    .by_url
                    .iter()
                    .filter(|(k, _)| k.as_str() != url_key)
                    .min_by(|a, b| {
                        let ta = a.1.fetched_at.unwrap_or(f64::NEG_INFINITY);
                        let tb = b.1.fetched_at.unwrap_or(f64::NEG_INFINITY);
                        ta.total_cmp(&tb)
                    })
                    .map(|(k, _)| k.clone());
                if let Some(evict) = oldest_key {
                    entry.by_url.remove(&evict);
                } else {
                    break;
                }
            }
            entry.url = Some(url_key.to_string());
        }
        entry.ids = clean_ids;
        entry.fetched_at = Some(now_secs);
        let mut encoded = serde_json::to_string_pretty(&cache)?;
        encoded.push('\n');
        atomic_write_bytes(&path, encoded.as_bytes(), true)
    })
}

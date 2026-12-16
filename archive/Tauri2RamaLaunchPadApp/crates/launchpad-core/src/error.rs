use thiserror::Error;

pub type Result<T> = std::result::Result<T, Error>;

#[derive(Debug, Error)]
pub enum Error {
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
    #[error("json error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("registry file is not valid TOML: {0}")]
    Toml(#[from] toml::de::Error),
    #[error("unknown app '{0}'")]
    UnknownApp(String),
    #[error("{0}")]
    Invalid(String),
    #[error("dependency problem: {0}")]
    Deps(String),
}

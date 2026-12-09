use super::io;
use crate::Result;
use serde::Deserialize;
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read};

struct Unique(Value);
impl<'de> serde::Deserialize<'de> for Unique {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        struct Visitor;
        impl<'de> serde::de::Visitor<'de> for Visitor {
            type Value = Unique;
            fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
                f.write_str("JSON value with unique keys")
            }
            fn visit_bool<E: serde::de::Error>(self, v: bool) -> std::result::Result<Unique, E> {
                Ok(Unique(json!(v)))
            }
            fn visit_i64<E: serde::de::Error>(self, v: i64) -> std::result::Result<Unique, E> {
                Ok(Unique(json!(v)))
            }
            fn visit_u64<E: serde::de::Error>(self, v: u64) -> std::result::Result<Unique, E> {
                Ok(Unique(json!(v)))
            }
            fn visit_f64<E: serde::de::Error>(self, v: f64) -> std::result::Result<Unique, E> {
                Ok(Unique(json!(v)))
            }
            fn visit_str<E: serde::de::Error>(self, v: &str) -> std::result::Result<Unique, E> {
                Ok(Unique(json!(v)))
            }
            fn visit_string<E: serde::de::Error>(
                self,
                v: String,
            ) -> std::result::Result<Unique, E> {
                Ok(Unique(json!(v)))
            }
            fn visit_none<E: serde::de::Error>(self) -> std::result::Result<Unique, E> {
                Ok(Unique(Value::Null))
            }
            fn visit_unit<E: serde::de::Error>(self) -> std::result::Result<Unique, E> {
                Ok(Unique(Value::Null))
            }
            fn visit_seq<A: serde::de::SeqAccess<'de>>(
                self,
                mut a: A,
            ) -> std::result::Result<Unique, A::Error> {
                let mut values = Vec::new();
                while let Some(Unique(v)) = a.next_element()? {
                    values.push(v)
                }
                Ok(Unique(Value::Array(values)))
            }
            fn visit_map<A: serde::de::MapAccess<'de>>(
                self,
                mut a: A,
            ) -> std::result::Result<Unique, A::Error> {
                let mut values = serde_json::Map::new();
                while let Some((k, Unique(v))) = a.next_entry::<String, Unique>()? {
                    if values.insert(k, v).is_some() {
                        return Err(serde::de::Error::custom("Duplicate JSON fields"));
                    }
                }
                Ok(Unique(Value::Object(values)))
            }
        }
        d.deserialize_any(Visitor)
    }
}
pub fn read_json(reader: impl Read, limit: usize) -> Result<Value> {
    let mut data = Vec::new();
    reader
        .take((limit + 1) as u64)
        .read_to_end(&mut data)
        .map_err(io::err)?;
    if data.len() > limit {
        return Err("Hook input exceeds the size limit".into());
    }
    let data = data.strip_prefix(&[0xef, 0xbb, 0xbf]).unwrap_or(&data);
    let Unique(v) = serde_json::from_slice(data).map_err(|_| "Invalid UTF-8 JSON hook input")?;
    object(v)
}

pub fn read_hook_json(reader: impl Read, limit: usize) -> Result<Value> {
    // Codex sends one JSON object. The launcher may still hold the input pipe open.
    let mut input = BufReader::new(reader.take((limit + 1) as u64));
    if input.fill_buf().map_err(io::err)?.first() == Some(&0xef) {
        let mut bom = [0; 3];
        input.read_exact(&mut bom).map_err(io::err)?;
        if bom != [0xef, 0xbb, 0xbf] {
            return Err("Invalid UTF-8 JSON hook input".into());
        }
    }
    let mut parser = serde_json::Deserializer::from_reader(&mut input);
    let value = Unique::deserialize(&mut parser);
    if input.get_ref().limit() == 0 {
        return Err("Hook input exceeds the size limit".into());
    }
    let Unique(v) = value.map_err(|_| "Invalid UTF-8 JSON hook input")?;
    if input
        .buffer()
        .iter()
        .any(|byte| !matches!(byte, b' ' | b'\t' | b'\r' | b'\n'))
    {
        return Err("Unexpected data after the hook input".into());
    }
    object(v)
}

fn object(v: Value) -> Result<Value> {
    if !v.is_object() {
        return Err("Expected a JSON object".into());
    }
    Ok(v)
}

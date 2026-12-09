use super::{contained, excluded_dir, read, require, Result, EXCLUDED_DIRECTORIES};
use pulldown_cmark::{Event, HeadingLevel, LinkType, Options, Parser, Tag, TagEnd};
use regex::{Captures, Regex};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::LazyLock;

fn parser(text: &str) -> Parser<'_> {
    Parser::new_ext(
        text,
        Options::ENABLE_TABLES
            | Options::ENABLE_STRIKETHROUGH
            | Options::ENABLE_TASKLISTS
            | Options::ENABLE_FOOTNOTES
            | Options::ENABLE_YAML_STYLE_METADATA_BLOCKS
            | Options::ENABLE_GFM,
    )
}

struct DescriptionSection {
    level: HeadingLevel,
    title: String,
    filled: bool,
}

fn description_sections(text: &str) -> Vec<DescriptionSection> {
    let mut sections: Vec<DescriptionSection> = Vec::new();
    let mut in_title = false;
    let mut depth = 0;
    for (event, span) in parser(text).into_offset_iter() {
        let top_level = match &event {
            Event::Start(_) => {
                depth += 1;
                depth == 1
            }
            Event::End(_) => {
                depth -= 1;
                depth == 0
            }
            _ => false,
        };
        match event {
            Event::Start(Tag::Heading { level, .. }) if top_level => {
                sections.push(DescriptionSection {
                    level,
                    title: String::new(),
                    filled: false,
                });
                in_title = true;
            }
            Event::End(TagEnd::Heading(_)) if top_level => in_title = false,
            Event::Text(value) | Event::Code(value) => {
                if let Some(section) = sections.last_mut() {
                    if in_title {
                        section.title.push_str(&value);
                    } else if !value.trim().is_empty() {
                        section.filled = true;
                    }
                }
            }
            Event::Start(Tag::Image { .. }) if !in_title => {
                if let Some(section) = sections.last_mut() {
                    section.filled = true;
                }
            }
            Event::Start(Tag::HtmlBlock) | Event::InlineHtml(_) if !in_title => {
                if let Some(section) = sections.last_mut() {
                    html_attributes(&text[span], |tag, name, value| {
                        if tag.eq_ignore_ascii_case("img")
                            && name.eq_ignore_ascii_case("src")
                            && !value.trim().is_empty()
                        {
                            section.filled = true;
                        }
                    });
                }
            }
            _ => (),
        }
    }
    sections
}

pub(super) fn check_description(template: &str, body: &str) -> Result<()> {
    let expected = description_sections(template);
    require(
        !expected.is_empty(),
        "У шаблона нет Markdown-заголовков. Сверьте его вручную.",
    )?;
    let sections = description_sections(body);
    let mut remaining = sections.iter();
    for required in expected {
        let title = required.title.trim();
        let actual = remaining
            .find(|section| section.level == required.level && section.title.trim() == title)
            .ok_or_else(|| format!("Нет раздела «{title}» в порядке выбранного шаблона"))?;
        let filled = actual.filled
            || remaining
                .clone()
                .take_while(|section| section.level as u8 > actual.level as u8)
                .any(|section| section.filled);
        require(filled, format!("Раздел «{title}» пуст"))?;
    }
    Ok(())
}

pub(super) fn targets(text: &str, include_images: bool) -> Vec<String> {
    let mut found = Vec::new();
    for (event, span) in parser(text).into_offset_iter() {
        match event {
            Event::Start(Tag::Link {
                link_type: LinkType::Email,
                ..
            }) => (),
            Event::Start(Tag::Link { dest_url, .. }) => found.push(dest_url.into_string()),
            Event::Start(Tag::Image { dest_url, .. }) if include_images => {
                found.push(dest_url.into_string());
            }
            Event::Start(Tag::HtmlBlock) | Event::InlineHtml(_) => {
                html_attributes(&text[span], |tag, name, value| {
                    if (tag.eq_ignore_ascii_case("a") && name.eq_ignore_ascii_case("href"))
                        || (include_images
                            && tag.eq_ignore_ascii_case("img")
                            && name.eq_ignore_ascii_case("src"))
                    {
                        found.push(value.to_owned());
                    }
                });
            }
            _ => (),
        }
    }
    found
}

fn html_attributes(html: &str, mut visit: impl FnMut(&str, &str, &str)) {
    let tags =
        rx!(r#"(?is)<!--.*?(?:-->|\z)|<([a-z][a-z0-9:-]*)\b((?:[^<>"']|"[^"]*"|'[^']*')*)>"#);
    let attributes =
        rx!(r#"(?i)\s+([^\s"'<>/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>\x60]+)))?"#);
    for tag in tags.captures_iter(html) {
        let Some(name) = tag.get(1) else { continue };
        for attr in attributes.captures_iter(&tag[2]) {
            if let Some(value) = (2..=4).find_map(|i| attr.get(i)) {
                let value = rx!(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);")
                    .replace_all(value.as_str(), |entity: &Captures<'_>| {
                        parser(&entity[0])
                            .find_map(|event| match event {
                                Event::Text(value) => Some(value.into_string()),
                                _ => None,
                            })
                            .unwrap_or_else(|| entity[0].to_owned())
                    });
                visit(name.as_str(), &attr[1], &value);
            }
        }
    }
}

fn sections(text: &str) -> HashSet<String> {
    let mut headings = HashSet::new();
    let mut next_suffix = HashMap::new();
    let mut explicit = HashSet::new();
    let mut heading = None;
    let mut image_depth = 0;
    for (event, span) in parser(text).into_offset_iter() {
        match event {
            Event::Start(Tag::Heading { .. }) => heading = Some(String::new()),
            Event::End(TagEnd::Heading(_)) => {
                let title = heading.take().unwrap();
                let title = title.trim().to_lowercase();
                let base = rx!(r"[^\p{Alphabetic}\p{M}\p{Nd}\p{Nl}\p{Pc} -]+")
                    .replace_all(&title, "")
                    .replace(' ', "-");
                let suffix = next_suffix.entry(base.clone()).or_insert(0usize);
                let mut anchor = base.clone();
                while !headings.insert(anchor) {
                    *suffix += 1;
                    anchor = format!("{base}-{suffix}");
                }
            }
            Event::Start(Tag::Image { .. }) => image_depth += 1,
            Event::End(TagEnd::Image) => image_depth -= 1,
            Event::Text(value) | Event::Code(value) if image_depth == 0 => {
                if let Some(title) = &mut heading {
                    title.push_str(&value);
                }
            }
            Event::Start(Tag::HtmlBlock) | Event::InlineHtml(_) => {
                html_attributes(&text[span], |tag, name, value| {
                    if name.eq_ignore_ascii_case("id")
                        || (tag.eq_ignore_ascii_case("a") && name.eq_ignore_ascii_case("name"))
                    {
                        explicit.insert(value.to_owned());
                        explicit.insert(value.to_lowercase());
                    }
                });
            }
            _ => (),
        }
    }
    headings.extend(explicit);
    headings
}

pub(super) fn is_markdown(path: &Path) -> bool {
    path.extension()
        .and_then(|v| v.to_str())
        .is_some_and(|v| v.eq_ignore_ascii_case("md") || v.eq_ignore_ascii_case("markdown"))
}

pub(super) struct Links {
    root: PathBuf,
    sections: HashMap<PathBuf, HashSet<String>>,
}

impl Links {
    pub(super) fn new(root: &Path) -> Result<Self> {
        Ok(Self {
            root: root.canonicalize().map_err(|e| e.to_string())?,
            sections: HashMap::new(),
        })
    }

    pub(super) fn read_document(&self, path: &Path) -> Result<String> {
        let file = path
            .canonicalize()
            .map_err(|e| format!("{}: {e}", path.display()))?;
        let relative = file
            .strip_prefix(&self.root)
            .map_err(|_| format!("{}: документ вне пакета", path.display()))?;
        require(
            !relative.iter().any(|part| {
                part.to_str()
                    .is_some_and(|v| excluded_dir(v, EXCLUDED_DIRECTORIES))
            }),
            format!("{}: документ в служебном каталоге", path.display()),
        )?;
        read(&file)
    }

    pub(super) fn check(&mut self, source: &Path, text: &str) -> Result<()> {
        for target in targets(text, true) {
            self.check_target(source, &target)
                .map_err(|reason| format!("{}: ссылка «{target}»: {reason}", source.display()))?;
        }
        Ok(())
    }

    pub(super) fn navigation(&self, source: &Path, text: &str) -> Result<Vec<(PathBuf, String)>> {
        let mut destinations = Vec::new();
        for target in targets(text, false) {
            if let Some(destination) = self.local_target(source, &target)? {
                destinations.push(destination);
            }
        }
        Ok(destinations)
    }

    fn local_target(&self, source: &Path, target: &str) -> Result<Option<(PathBuf, String)>> {
        if target.starts_with("//")
            || (rx!(r"^[a-zA-Z][a-zA-Z0-9+.-]*:").is_match(target)
                && !rx!(r"^[a-zA-Z]:[/\\]").is_match(target))
        {
            return Ok(None);
        }
        let (location, fragment) = target.split_once('#').unwrap_or((target, ""));
        let location = location.split('?').next().unwrap_or_default();
        let parent = source.parent().ok_or("Нет родительского каталога")?;
        let file = if location.is_empty() {
            contained(
                &self.root,
                parent,
                source.file_name().ok_or("Нет имени файла")?,
                false,
            )?
        } else if let Some(relative) = location.strip_prefix('/') {
            contained(&self.root, &self.root, super::unquote(relative), true)?
        } else {
            contained(&self.root, parent, super::unquote(location), true)?
        };
        Ok(Some((file, super::unquote(fragment))))
    }

    fn check_target(&mut self, source: &Path, target: &str) -> Result<()> {
        let Some((file, anchor)) = self.local_target(source, target)? else {
            return Ok(());
        };
        if !anchor.is_empty() && is_markdown(&file) && file.is_file() {
            if !self.sections.contains_key(&file) {
                let document = self.read_document(&file)?;
                self.sections.insert(file.clone(), sections(&document));
            }
            require(
                self.sections[&file].contains(&anchor),
                format!("в {} нет раздела «{anchor}»", file.display()),
            )?;
        }
        Ok(())
    }
}

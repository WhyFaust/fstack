use std::{
    fs,
    path::{Path, PathBuf},
};

pub fn source() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(2)
        .unwrap()
}

pub fn package(parent: &Path) -> PathBuf {
    let root = parent.join("package");
    copy_tree(source(), &root);
    root
}

fn copy_tree(from: &Path, to: &Path) {
    fs::create_dir(to).unwrap();
    for entry in fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let name = entry.file_name();
        if matches!(
            name.to_str(),
            Some(".git" | "target" | "bin" | "dist" | "work" | "__pycache__")
        ) || name.to_string_lossy().starts_with(".env")
        {
            continue;
        }
        let dest = to.join(name);
        let kind = entry.file_type().unwrap();
        if kind.is_dir() {
            copy_tree(&entry.path(), &dest);
        } else if kind.is_file() {
            fs::copy(entry.path(), dest).unwrap();
        }
    }
}

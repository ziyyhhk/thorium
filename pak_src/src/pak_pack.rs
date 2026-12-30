// pub fn pak_pack

use std::fs::{read, File};
use std::io::{BufReader, BufWriter, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

use crate::pak_brotli::brotli_calculate_decompressed_size_from_reader;
use crate::pak_def::{checked_add_usize, PakAlias, PakBase, PakEntry};
use crate::pak_error::PakError;
use crate::pak_error::PakError::{
    PakPackBrotliDecompressError,
    PakPackReadResourceError,
    PakPackResourceOffsetOverflow,
    PakPackWriteFileError,
    PakReadIndexFileFail,
};
use crate::pak_file_io::{pak_read_files, PakFileContent};
use crate::pak_file_type::{BROTLI_CONST, BROTLI_HEADER_SIZE};
use crate::pak_index::{pak_index_is_edge_v5, NumDigits, PakIndexCompression};
use crate::PakIndex;

const STREAM_BUFFER_CAPACITY: usize = 64 * 1024;
// Retaining one open handle per resource avoids a second open at copy
// time, but unbounded retention risks EMFILE. Above this many entries
// (decided from the parsed index before any file is opened) handles are
// dropped during planning and resources are reopened at copy time.
const MAX_RETAINED_STREAMING_FILE_HANDLES: usize = 512;

struct PakPackParts<T: Copy + Into<u32> + Default + TryFrom<u32> + NumDigits + 'static> {
    pak_index: PakIndex<T>,
    pak_files: Vec<PakFileContent>,
    resource_entries: Vec<PakEntry<T>>,
    alias_size: usize,
    total_size: usize,
}

struct PakPackStreamingResource {
    resource_id: u32,
    file_path: PathBuf,
    raw_len: usize,
    packed_len: usize,
    brotli_header: Option<[u8; BROTLI_HEADER_SIZE]>,
    // Retained planning handle when the entry count is within
    // MAX_RETAINED_STREAMING_FILE_HANDLES; None means reopen at copy time.
    file: Option<File>,
}

struct PakPackStreamingParts<T: Copy + Into<u32> + Default + TryFrom<u32> + NumDigits + 'static> {
    pak_index: PakIndex<T>,
    resources: Vec<PakPackStreamingResource>,
    resource_entries: Vec<PakEntry<T>>,
    alias_size: usize,
    total_size: usize,
}

pub struct PakPackStats {
    pub resource_count: u32,
    pub alias_count: u32,
    pub version: u32,
    pub encoding: u8,
    pub total_size: usize,
}

pub fn pak_pack_index_path(
    index_path_str: String,
    output_path: String,
    edge_v5: bool,
) -> Result<PakPackStats, PakError> {
    let index_path = Path::new(&index_path_str);
    let index_dir = index_path.parent().unwrap_or(Path::new(""));
    let index_file = match read(index_path) {
        Ok(vec) => vec,
        Err(err) => {
            return Err(PakReadIndexFileFail(index_path_str, err));
        }
    };
    if edge_v5 || pak_index_is_edge_v5(&index_file)? {
        pak_pack_index_path_impl::<u32>(&index_file, index_dir, output_path)
    } else {
        pak_pack_index_path_impl::<u16>(&index_file, index_dir, output_path)
    }
}

pub fn pak_pack_index_vec<T: Copy + Into<u32> + Default + TryFrom<u32> + NumDigits + 'static>(
    pak_index_buf: &[u8],
    index_dir: &Path,
) -> Result<Vec<u8>, PakError> {
    let parts = pak_pack_parts::<T>(pak_index_buf, index_dir)?;
    let mut vec = Vec::with_capacity(parts.total_size);
    pak_pack_write(
        &parts.pak_index,
        &parts.pak_files,
        &parts.resource_entries,
        parts.alias_size,
        &mut vec,
    )
    .expect("Vec<u8> writes are infallible");
    Ok(vec)
}

fn pak_pack_parts<T: Copy + Into<u32> + Default + TryFrom<u32> + NumDigits + 'static>(
    pak_index_buf: &[u8],
    index_dir: &Path,
) -> Result<PakPackParts<T>, PakError> {
    let pak_index = PakIndex::<T>::from_ini_buf(pak_index_buf)?;
    let pak_files = pak_read_files(index_dir, &pak_index.entry_vec)?;
    let pak_header = pak_index.header.as_ref();
    let header_size = pak_header.size();
    let resource_size = pak_header.resource_size()?;
    let alias_size = pak_header.alias_size()?;
    let resource_base_offset = checked_add_usize(
        checked_add_usize(header_size, resource_size, "resource base offset")?,
        alias_size,
        "resource base offset",
    )?;
    let mut resource_offset = resource_base_offset;
    let mut resource_entries = Vec::with_capacity(pak_files.len() + 1);
    for file in &pak_files {
        let resource_id = file
            .resource_id
            .try_into()
            .map_err(|_| PakError::PakResourceIdOutOfRange(file.resource_id))?;
        if resource_offset > u32::MAX as usize {
            return Err(PakPackResourceOffsetOverflow(
                file.resource_id,
                resource_offset,
            ));
        }
        let mut resource_entry = PakEntry::new();
        resource_entry.write_resource_id(resource_id);
        resource_entry.write_offset(resource_offset as u32);
        resource_entries.push(resource_entry);
        resource_offset =
            checked_add_usize(resource_offset, file.content.len(), "resource offset")?;
    }
    if resource_offset > u32::MAX as usize {
        return Err(PakPackResourceOffsetOverflow(0, resource_offset));
    }
    let mut resource_entry = PakEntry::new();
    resource_entry.write_offset(resource_offset as u32);
    resource_entries.push(resource_entry);

    Ok(PakPackParts {
        pak_index,
        pak_files,
        resource_entries,
        alias_size,
        total_size: resource_offset,
    })
}

fn pak_pack_streaming_parts<T: Copy + Into<u32> + Default + TryFrom<u32> + NumDigits + 'static>(
    pak_index_buf: &[u8],
    index_dir: &Path,
) -> Result<PakPackStreamingParts<T>, PakError> {
    let pak_index = PakIndex::<T>::from_ini_buf(pak_index_buf)?;
    let retain_handles = pak_index.entry_vec.len() <= MAX_RETAINED_STREAMING_FILE_HANDLES;
    let mut resources = Vec::with_capacity(pak_index.entry_vec.len());
    for entry in &pak_index.entry_vec {
        let file_path_buf = index_dir.join(&entry.file_name);
        // Open during planning so read failures keep the original
        // PakPackReadResourceError mapping and happen before the output
        // file is created; the length comes from this handle's metadata.
        let file = File::open(&file_path_buf)
            .map_err(|err| PakPackReadResourceError(file_path_buf.clone(), err))?;
        let metadata = file
            .metadata()
            .map_err(|err| PakPackReadResourceError(file_path_buf.clone(), err))?;
        if !metadata.is_file() {
            return Err(PakPackReadResourceError(
                file_path_buf.clone(),
                std::io::Error::new(
                    std::io::ErrorKind::InvalidInput,
                    "resource is not a regular file",
                ),
            ));
        }
        let raw_len = usize::try_from(metadata.len())
            .map_err(|_| PakError::PakArithmeticOverflow("resource offset"))?;
        let brotli_header = match entry.compression {
            PakIndexCompression::Raw => None,
            PakIndexCompression::BrotliCompressed => {
                // Borrow the handle so it can be retained for the copy
                // phase; the seek to offset 0 there resets the position
                // advanced by this counting read.
                let size = {
                    let mut reader = BufReader::with_capacity(STREAM_BUFFER_CAPACITY, &file);
                    brotli_calculate_decompressed_size_from_reader(&mut reader).map_err(|err| {
                        PakPackBrotliDecompressError(file_path_buf.clone(), err)
                    })?
                };
                let mut header = [0u8; BROTLI_HEADER_SIZE];
                header[..BROTLI_CONST.len()].copy_from_slice(&BROTLI_CONST);
                let size_bytes = size.to_le_bytes();
                header[BROTLI_CONST.len()..].copy_from_slice(
                    &size_bytes[..(BROTLI_HEADER_SIZE - BROTLI_CONST.len())],
                );
                Some(header)
            }
        };
        let packed_len = if brotli_header.is_some() {
            checked_add_usize(raw_len, BROTLI_HEADER_SIZE, "resource offset")?
        } else {
            raw_len
        };
        resources.push(PakPackStreamingResource {
            resource_id: entry.resource_id,
            file_path: file_path_buf,
            raw_len,
            packed_len,
            brotli_header,
            file: if retain_handles { Some(file) } else { None },
        });
    }
    let pak_header = pak_index.header.as_ref();
    let header_size = pak_header.size();
    let resource_size = pak_header.resource_size()?;
    let alias_size = pak_header.alias_size()?;
    let resource_base_offset = checked_add_usize(
        checked_add_usize(header_size, resource_size, "resource base offset")?,
        alias_size,
        "resource base offset",
    )?;
    let mut resource_offset = resource_base_offset;
    let mut resource_entries = Vec::with_capacity(resources.len() + 1);
    for resource in &resources {
        let resource_id = resource
            .resource_id
            .try_into()
            .map_err(|_| PakError::PakResourceIdOutOfRange(resource.resource_id))?;
        if resource_offset > u32::MAX as usize {
            return Err(PakPackResourceOffsetOverflow(
                resource.resource_id,
                resource_offset,
            ));
        }
        let mut resource_entry = PakEntry::new();
        resource_entry.write_resource_id(resource_id);
        resource_entry.write_offset(resource_offset as u32);
        resource_entries.push(resource_entry);
        resource_offset =
            checked_add_usize(resource_offset, resource.packed_len, "resource offset")?;
    }
    if resource_offset > u32::MAX as usize {
        return Err(PakPackResourceOffsetOverflow(0, resource_offset));
    }
    let mut resource_entry = PakEntry::new();
    resource_entry.write_offset(resource_offset as u32);
    resource_entries.push(resource_entry);

    Ok(PakPackStreamingParts {
        pak_index,
        resources,
        resource_entries,
        alias_size,
        total_size: resource_offset,
    })
}

fn pak_pack_copy_resource<R, W>(
    reader: &mut R,
    writer: &mut W,
    raw_len: usize,
) -> std::io::Result<()>
where
    R: Read,
    W: Write,
{
    let copied = std::io::copy(reader, writer)?;
    if copied != raw_len as u64 {
        return Err(std::io::Error::new(
            std::io::ErrorKind::UnexpectedEof,
            "resource file changed size while packing",
        ));
    }
    Ok(())
}

fn pak_pack_write_streaming<T, W>(
    pak_index: &PakIndex<T>,
    resources: &mut [PakPackStreamingResource],
    resource_entries: &[PakEntry<T>],
    alias_size: usize,
    writer: &mut W,
) -> std::io::Result<()>
where
    T: Copy + Into<u32> + Default + TryFrom<u32> + NumDigits + 'static,
    W: Write,
{
    writer.write_all(pak_index.header.as_bytes())?;
    for entry in resource_entries {
        writer.write_all(entry.as_bytes())?;
    }
    writer.write_all(PakAlias::serialize_slice(&pak_index.alias_vec, alias_size))?;
    for resource in resources.iter_mut() {
        if let Some(brotli_header) = &resource.brotli_header {
            writer.write_all(brotli_header)?;
        }
        let raw_len = resource.raw_len;
        // Retained brotli handles were read during planning, so their
        // offset must be reset; retained raw handles were never read
        // (open + metadata only), so their offset is already 0.
        let needs_seek = resource.brotli_header.is_some();
        match resource.file.as_mut() {
            Some(file) => {
                if needs_seek {
                    file.seek(SeekFrom::Start(0))?;
                }
                let mut reader = BufReader::with_capacity(STREAM_BUFFER_CAPACITY, &mut *file);
                pak_pack_copy_resource(&mut reader, writer, raw_len)?;
            }
            None => {
                let file = File::open(&resource.file_path)?;
                let mut reader = BufReader::with_capacity(STREAM_BUFFER_CAPACITY, file);
                pak_pack_copy_resource(&mut reader, writer, raw_len)?;
            }
        }
    }
    Ok(())
}

fn pak_pack_index_path_impl<T: Copy + Into<u32> + Default + TryFrom<u32> + NumDigits + 'static>(
    pak_index_buf: &[u8],
    index_dir: &Path,
    output_path: String,
) -> Result<PakPackStats, PakError> {
    let mut parts = pak_pack_streaming_parts::<T>(pak_index_buf, index_dir)?;
    let stats = PakPackStats {
        resource_count: parts.pak_index.header.read_resource_count(),
        alias_count: parts.pak_index.header.read_alias_count(),
        version: parts.pak_index.header.read_version(),
        encoding: parts.pak_index.header.read_encoding(),
        total_size: parts.total_size,
    };
    let file = File::create(Path::new(&output_path))
        .map_err(|err| PakPackWriteFileError(output_path.clone(), err))?;
    let mut writer = BufWriter::with_capacity(STREAM_BUFFER_CAPACITY, file);
    pak_pack_write_streaming(
        &parts.pak_index,
        &mut parts.resources,
        &parts.resource_entries,
        parts.alias_size,
        &mut writer,
    )
    .map_err(|err| PakPackWriteFileError(output_path.clone(), err))?;
    writer
        .flush()
        .map_err(|err| PakPackWriteFileError(output_path, err))?;
    Ok(stats)
}

fn pak_pack_write<T, W>(
    pak_index: &PakIndex<T>,
    pak_files: &[PakFileContent],
    resource_entries: &[PakEntry<T>],
    alias_size: usize,
    writer: &mut W,
) -> std::io::Result<()>
where
    T: Copy + Into<u32> + Default + TryFrom<u32> + NumDigits + 'static,
    W: Write,
{
    writer.write_all(pak_index.header.as_bytes())?;
    for entry in resource_entries {
        writer.write_all(entry.as_bytes())?;
    }
    writer.write_all(PakAlias::serialize_slice(&pak_index.alias_vec, alias_size))?;
    for file in pak_files {
        writer.write_all(&file.content)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::time::{SystemTime, UNIX_EPOCH};

    use super::*;

    #[test]
    fn pak_pack_index_path_matches_vec_output() {
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "chrome-pak-customizer-pack-{0}-{1}",
            std::process::id(),
            unique,
        ));
        fs::create_dir_all(&dir).unwrap();

        let index_path = dir.join("pak_index.ini");
        let output_path = dir.join("out.pak");
        fs::write(dir.join("1.txt"), b"hello world").unwrap();
        fs::write(
            &index_path,
            b"[Global]\nversion=4\nencoding=0\n\n[Resources]\n1=1.txt\n",
        )
        .unwrap();

        let vec =
            pak_pack_index_vec::<u16>(fs::read(&index_path).unwrap().as_slice(), &dir).unwrap();
        pak_pack_index_path(
            index_path.to_string_lossy().into_owned(),
            output_path.to_string_lossy().into_owned(),
            false,
        )
        .unwrap();
        let file_bytes = fs::read(&output_path).unwrap();
        assert_eq!(file_bytes, vec);

        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn pak_pack_index_path_uses_edge_v5_marker_without_flag() {
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "chrome-pak-customizer-pack-edge-{0}-{1}",
            std::process::id(),
            unique,
        ));
        fs::create_dir_all(&dir).unwrap();

        let index_path = dir.join("pak_index.ini");
        let output_path = dir.join("out.pak");
        fs::write(dir.join("1.txt"), b"hello").unwrap();
        fs::write(
            &index_path,
            b"[Global]\nversion=5\nencoding=0\nformat=edge-v5\n\n[Resources]\n1=1.txt\n",
        )
        .unwrap();

        pak_pack_index_path(
            index_path.to_string_lossy().into_owned(),
            output_path.to_string_lossy().into_owned(),
            false,
        )
        .unwrap();
        let pak = fs::read(&output_path).unwrap();
        assert_eq!(&pak[0..4], &[5, 0, 0, 0]);
        assert_eq!(&pak[8..12], &[1, 0, 0, 0]);
        assert_eq!(&pak[12..16], &[0, 0, 0, 0]);

        fs::remove_dir_all(&dir).unwrap();
    }

    fn unique_temp_dir(name: &str) -> std::path::PathBuf {
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        std::env::temp_dir().join(format!(
            "chrome-pak-customizer-pack-{0}-{1}-{2}",
            name,
            std::process::id(),
            unique,
        ))
    }

    fn assert_streaming_path_matches_vec<T>(dir: &std::path::Path)
    where
        T: Copy + Into<u32> + Default + TryFrom<u32> + crate::pak_index::NumDigits + 'static,
    {
        let index_path = dir.join("pak_index.ini");
        let output_path = dir.join("out.pak");
        let expected =
            pak_pack_index_vec::<T>(fs::read(&index_path).unwrap().as_slice(), dir).unwrap();
        pak_pack_index_path(
            index_path.to_string_lossy().into_owned(),
            output_path.to_string_lossy().into_owned(),
            false,
        )
        .unwrap();
        assert_eq!(fs::read(&output_path).unwrap(), expected);
    }

    #[test]
    fn pak_pack_streaming_matches_vec_for_non_brotli_files() {
        let dir = unique_temp_dir("streaming-raw");
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("1.txt"), b"hello").unwrap();
        fs::write(dir.join("2.bin"), b"\x00\x01\x02\xff").unwrap();
        fs::write(
            dir.join("pak_index.ini"),
            b"[Global]\nversion=4\nencoding=0\n\n[Resources]\n1=1.txt\n2=2.bin\n",
        )
        .unwrap();

        assert_streaming_path_matches_vec::<u16>(&dir);

        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn pak_pack_streaming_matches_vec_for_empty_file() {
        let dir = unique_temp_dir("streaming-empty");
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("1.txt"), b"").unwrap();
        fs::write(dir.join("2.txt"), b"hello").unwrap();
        fs::write(
            dir.join("pak_index.ini"),
            b"[Global]\nversion=4\nencoding=0\n\n[Resources]\n1=1.txt\n2=2.txt\n",
        )
        .unwrap();

        assert_streaming_path_matches_vec::<u16>(&dir);

        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn pak_pack_streaming_matches_vec_for_brotli_resource() {
        let dir = unique_temp_dir("streaming-brotli");
        fs::create_dir_all(&dir).unwrap();
        // Brotli stream (quality 5, lgwin 22) decompressing to
        // b"hello brotli world" (18 bytes).
        let brotli_payload: [u8; 22] = [
            139, 8, 128, 104, 101, 108, 108, 111, 32, 98, 114, 111, 116, 108, 105, 32, 119, 111,
            114, 108, 100, 3,
        ];
        fs::write(dir.join("1.br"), brotli_payload).unwrap();
        fs::write(dir.join("2.txt"), b"after").unwrap();
        fs::write(
            dir.join("pak_index.ini"),
            b"[Global]\nversion=4\nencoding=0\n\n[Resources]\n1=1.br:::BrotliCompressed\n2=2.txt\n",
        )
        .unwrap();

        assert_streaming_path_matches_vec::<u16>(&dir);

        // Independent oracle for the Chromium brotli header: a v4 pak with
        // two resources puts the first resource at offset 9 + 3 * 6 = 27;
        // its 8-byte header is BROTLI_CONST plus the decompressed size (18)
        // truncated to 6 little-endian bytes.
        let expected = pak_pack_index_vec::<u16>(
            fs::read(dir.join("pak_index.ini")).unwrap().as_slice(),
            &dir,
        )
        .unwrap();
        assert_eq!(&expected[27..35], &[0x1e, 0x9b, 18, 0, 0, 0, 0, 0]);
        assert_eq!(&expected[35..57], &brotli_payload[..]);

        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn pak_pack_streaming_matches_vec_for_multiple_files_with_alias() {
        let dir = unique_temp_dir("streaming-alias");
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("1.txt"), b"hello").unwrap();
        fs::write(dir.join("2.txt"), b"world!").unwrap();
        fs::write(
            dir.join("pak_index.ini"),
            b"[Global]\nversion=5\nencoding=0\n\n[Resources]\n1=1.txt\n2=2.txt\n\n[Alias]\n3=0\n",
        )
        .unwrap();

        assert_streaming_path_matches_vec::<u16>(&dir);

        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn pak_pack_streaming_matches_vec_for_edge_v5_with_alias() {
        let dir = unique_temp_dir("streaming-edge-alias");
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("1.txt"), b"hello").unwrap();
        fs::write(
            dir.join("pak_index.ini"),
            b"[Global]\nversion=5\nencoding=0\nformat=edge-v5\n\n[Resources]\n1=1.txt\n\n[Alias]\n2=0\n",
        )
        .unwrap();

        assert_streaming_path_matches_vec::<u32>(&dir);

        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn pak_pack_streaming_rejects_invalid_brotli_without_creating_output() {
        let dir = unique_temp_dir("streaming-invalid-brotli");
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("1.br"), b"not a valid brotli payload").unwrap();
        let index_path = dir.join("pak_index.ini");
        let output_path = dir.join("out.pak");
        fs::write(
            &index_path,
            b"[Global]\nversion=4\nencoding=0\n\n[Resources]\n1=1.br:::BrotliCompressed\n",
        )
        .unwrap();

        let result = pak_pack_index_path(
            index_path.to_string_lossy().into_owned(),
            output_path.to_string_lossy().into_owned(),
            false,
        );
        assert!(matches!(
            result,
            Err(PakError::PakPackBrotliDecompressError(path, _))
                if path == dir.join("1.br")
        ));
        assert!(!output_path.exists());

        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn pak_pack_streaming_matches_vec_for_many_files() {
        let dir = unique_temp_dir("streaming-many");
        fs::create_dir_all(&dir).unwrap();
        let mut index = String::from("[Global]\nversion=4\nencoding=0\n\n[Resources]\n");
        for id in 1..=64u32 {
            fs::write(
                dir.join(format!("{0}.txt", id)),
                format!("content-{0}", id).into_bytes(),
            )
            .unwrap();
            index.push_str(&format!("{0}={0}.txt\n", id));
        }
        fs::write(dir.join("pak_index.ini"), index.as_bytes()).unwrap();

        assert_streaming_path_matches_vec::<u16>(&dir);

        fs::remove_dir_all(&dir).unwrap();
    }
}

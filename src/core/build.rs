// SPDX-License-Identifier: GPL-3.0-only
#[path = "../../build/metadata.rs"]
mod metadata;

struct CoreBuild;
impl CoreBuild {
    fn compile() -> Result<(), Box<dyn std::error::Error>> {
        println!("cargo:rerun-if-changed=build.rs");
        println!("cargo:rerun-if-changed=../../build/metadata.rs");
        println!("cargo:rerun-if-changed=proto/datafeed.proto");
        metadata::BuildMetadata::emit();
        tonic_prost_build::compile_protos("proto/datafeed.proto")?;
        Ok(())
    }
}
fn main() -> Result<(), Box<dyn std::error::Error>> {
    CoreBuild::compile()
}

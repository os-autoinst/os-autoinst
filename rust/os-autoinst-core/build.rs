fn main() {
    println!("cargo:rustc-cdylib-link-arg=-Wl,-soname,libos_autoinst_core.so");
    println!("cargo:rustc-link-lib=dylib=dl");
    println!("cargo:rerun-if-changed=build.rs");
}

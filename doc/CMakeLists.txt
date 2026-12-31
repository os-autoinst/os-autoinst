project(doc LANGUAGES NONE)
cmake_minimum_required(VERSION 3.17.0)

# Perl modules with user documentation were removed with the legacy implementation;
# the Python test API is documented by its docstrings and doc/architecture.md.
set(GENERATED_DOC_FILES)
set(GENERATED_DOC_FILES "${GENERATED_DOC_FILES}" PARENT_SCOPE)

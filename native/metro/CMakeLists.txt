cmake_minimum_required(VERSION 3.20)
project(metro LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_executable(metro main.cpp ctc.cpp mel.cpp)

# The port's own entry point: a wav in, a .npy of features out, so the front end can be
# checked against the five reference arrays with no model and no microphone.
add_executable(metro_mel mel_main.cpp mel.cpp)

# onnxruntime is optional on purpose. A build without it produces the decoder only, and the
# binary says so and exits 3 rather than pretending to run a model: the app falls back to
# whisper-cli, and a missing DLL must never turn into a crash.
if(DEFINED METRO_ORT_ROOT)
  find_path(ORT_INCLUDE onnxruntime_c_api.h PATHS "${METRO_ORT_ROOT}/include" NO_DEFAULT_PATH)
  find_library(ORT_LIB onnxruntime HINTS "${METRO_ORT_ROOT}/lib")
  if(NOT ORT_INCLUDE OR NOT ORT_LIB)
    message(FATAL_ERROR "METRO_ORT_ROOT is set to ${METRO_ORT_ROOT} but onnxruntime_c_api.h or onnxruntime.lib was not found there")
  endif()
  target_compile_definitions(metro PRIVATE METRO_WITH_ONNXRUNTIME=1)
  target_include_directories(metro PRIVATE "${ORT_INCLUDE}")
  target_link_libraries(metro PRIVATE "${ORT_LIB}")
  message(STATUS "metro: onnxruntime from ${METRO_ORT_ROOT}")
else()
  message(STATUS "metro: building without onnxruntime (decoder only)")
endif()

enable_testing()
add_test(NAME ctc_self_test COMMAND metro --self-test)

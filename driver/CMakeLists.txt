cmake_minimum_required(VERSION 3.16)
project(driver_jjsvr LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)

add_library(driver_jjsvr SHARED driver_jjsvr.cpp)
target_include_directories(driver_jjsvr PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
target_link_libraries(driver_jjsvr PRIVATE ws2_32)
set_target_properties(driver_jjsvr PROPERTIES PREFIX "")

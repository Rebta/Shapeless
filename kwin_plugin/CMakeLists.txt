cmake_minimum_required(VERSION 3.24)
project(kwin_effect_shapeless_glass VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(CMAKE_AUTORCC ON)
list(APPEND CMAKE_AUTOMOC_MACRO_NAMES
    "KWIN_EFFECT_FACTORY"
    "KWIN_EFFECT_FACTORY_SUPPORTED"
    "KWIN_EFFECT_FACTORY_ENABLED"
    "KWIN_EFFECT_FACTORY_SUPPORTED_ENABLED"
)

set(QT_MAJOR_VERSION 6)
find_package(ECM REQUIRED NO_MODULE)
list(APPEND CMAKE_MODULE_PATH ${ECM_MODULE_PATH})

include(KDEInstallDirs)
include(KDECMakeSettings)
include(KDECompilerSettings NO_POLICY_SCOPE)
set(CMAKE_LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")

find_package(Qt6 REQUIRED COMPONENTS Core Gui DBus Quick Widgets)
find_package(KF6 REQUIRED COMPONENTS CoreAddons Config WindowSystem)
find_package(KWin REQUIRED)

kcoreaddons_add_plugin(shapeless_glass
    SOURCES
        src/main.cpp
        src/shapeless_glass_effect.cpp
        shaders.qrc
    INSTALL_NAMESPACE "kwin/effects/plugins"
)

target_link_libraries(shapeless_glass PRIVATE
    KWin::kwin
    Qt6::Core
    Qt6::Gui
    Qt6::DBus
    KF6::CoreAddons
    KF6::ConfigCore
)

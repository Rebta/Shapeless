/*
    SPDX-License-Identifier: GPL-2.0-or-later
*/
#include "shapeless_glass_effect.h"

namespace KWin
{

KWIN_EFFECT_FACTORY_SUPPORTED_ENABLED(
    ShapelessGlassEffect,
    "metadata.json",
    return ShapelessGlassEffect::supported();,
    return true;
)

} // namespace KWin

#include "main.moc"


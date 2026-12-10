// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

#include "SethlansUnrealBuildInfo.h"

#include "SethlansBuildStamp.inl"

FString USethlansUnrealBuildInfo::GetBuildStamp()
{
	return FString(SETHLANS_BUILD_STAMP);
}

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "SethlansUnrealBuildInfo.generated.h"

/** Build facts of the Sethlans editor module, read by the plugin's Python side. */
UCLASS()
class SETHLANSUNREAL_API USethlansUnrealBuildInfo : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/** The source digest this module was built from ("dev" in a source checkout). */
	UFUNCTION(BlueprintPure, Category = "Sethlans")
	static FString GetBuildStamp();
};

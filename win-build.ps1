param(
    [string]$BuildDir = $env:HAKO_BUILD_DIR,

    [string]$Configuration = "Release",

    [string]$Generator = $env:CMAKE_GENERATOR,

    [string]$Platform = "x64",

    [Nullable[int]]$AssetNum = $null,

    [Nullable[int]]$ServiceMax = $null,

    [Nullable[int]]$RecvEventMax = $null,

    [Nullable[int]]$ServiceClientMax = $null,

    [Nullable[int]]$ChannelMax = $null,

    [string]$EnableHakoTimeMeasureFlag = $env:ENABLE_HAKO_TIME_MEASURE_FLAG,

    [string]$BuildCFlags = $env:BUILD_C_FLAGS,

    [string]$BuildDefaultsPath = $env:HAKO_BUILD_DEFAULTS_FILE,

    [string]$InstallPrefix = $env:HAKO_INSTALL_PREFIX,

    [string]$CoreConfigInstallDir = $env:HAKO_CORE_CONFIG_INSTALL_DIR,

    [string]$PythonInstallDir = $env:HAKO_PYTHON_INSTALL_DIR,

    [string]$PythonExecutable = $env:HAKO_PYTHON_EXECUTABLE,

    [string]$PythonBindingMode = $env:HAKO_PYTHON_BINDING_MODE,

    [string]$PythonWithSoabi = $env:HAKO_PYTHON_WITH_SOABI,

    [string]$CallbackAssetsShared = $env:HAKO_CALLBACK_ASSETS_SHARED,

    [string]$CoreShared = $env:HAKO_CORE_SHARED,

    [string]$EnableGTest = $env:HAKO_ENABLE_GTEST,

    [string]$CoreMmapPath = $env:HAKO_CORE_MMAP_PATH,

    [switch]$Clean
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Resolve-FullPath {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    if ([System.IO.Path]::IsPathRooted($Path)) {
        return [System.IO.Path]::GetFullPath($Path)
    }
    return [System.IO.Path]::GetFullPath((Join-Path (Get-Location) $Path))
}

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)]
        [string[]]$Command
    )

    Write-Host ("[RUN] " + ($Command -join " "))
    if ($Command.Length -gt 1) {
        & $Command[0] $Command[1..($Command.Length - 1)]
    }
    else {
        & $Command[0]
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $LASTEXITCODE"
    }
}

function Get-BuildDefaults {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Build defaults file not found: $Path"
    }

    $allowedKeys = @(
        "HAKO_DATA_MAX_ASSET_NUM",
        "HAKO_PDU_CHANNEL_MAX",
        "HAKO_RECV_EVENT_MAX",
        "HAKO_SERVICE_CLIENT_MAX",
        "HAKO_SERVICE_MAX",
        "HAKO_CLIENT_NAMELEN_MAX",
        "HAKO_SERVICE_NAMELEN_MAX"
    )
    $defaults = @{}
    foreach ($line in Get-Content -LiteralPath $Path) {
        $trimmed = $line.Trim()
        if ($trimmed.Length -eq 0 -or $trimmed.StartsWith("#")) {
            continue
        }
        $parts = $trimmed -split "=", 2
        if ($parts.Length -ne 2) {
            throw "Invalid build defaults entry: $trimmed"
        }
        $key = $parts[0].Trim()
        if ($key -notin $allowedKeys) {
            throw "Unknown build defaults key: $key"
        }
        if ($defaults.ContainsKey($key)) {
            throw "Duplicate build defaults key: $key"
        }
        $value = 0
        if (-not [int]::TryParse($parts[1].Trim(), [ref]$value) -or $value -le 0) {
            throw "Build default must be a positive integer: $key"
        }
        $defaults[$key] = $value
    }
    return $defaults
}

function Get-DefaultValue {
    param(
        [Parameter(Mandatory = $true)]
        [hashtable]$Defaults,
        [Parameter(Mandatory = $true)]
        [string]$Key
    )

    if (-not $Defaults.ContainsKey($Key)) {
        throw "Missing build default key: $Key"
    }
    return [int]$Defaults[$Key]
}

function Get-EffectiveAssetNum {
    param(
        [Nullable[int]]$Value,
        [int]$DefaultValue
    )

    if ($null -ne $Value) {
        if ($Value -gt $DefaultValue) {
            return [int]$Value
        }
        return $DefaultValue
    }

    if ($env:ASSET_NUM) {
        $envValue = [int]$env:ASSET_NUM
        if ($envValue -gt $DefaultValue) {
            return $envValue
        }
    }
    return $DefaultValue
}

function Get-EffectivePositiveInt {
    param(
        [Nullable[int]]$Value,
        [string]$EnvName,
        [int]$DefaultValue
    )

    if ($null -ne $Value) {
        if ($Value -gt 0) {
            return [int]$Value
        }
        return $DefaultValue
    }

    $envValueText = [Environment]::GetEnvironmentVariable($EnvName)
    if (-not [string]::IsNullOrWhiteSpace($envValueText)) {
        $envValue = [int]$envValueText
        if ($envValue -gt 0) {
            return $envValue
        }
    }
    return $DefaultValue
}

function Split-Flags {
    param([string]$Flags)

    if ([string]::IsNullOrWhiteSpace($Flags)) {
        return @()
    }
    return ($Flags -split '\s+') | Where-Object { $_ -ne "" }
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Resolve-FullPath -Path $scriptDir
if ([string]::IsNullOrWhiteSpace($BuildDir)) {
    $BuildDir = "build-win"
}
$buildDirPath = Resolve-FullPath -Path $BuildDir
$cmakeOptionFile = Join-Path $repoRoot "cmake-options/win-cmake-options.cmake"
if ([string]::IsNullOrWhiteSpace($BuildDefaultsPath)) {
    $buildDefaultsFile = Join-Path $repoRoot "cmake/hako_build_defaults.conf"
}
else {
    $buildDefaultsFile = Resolve-FullPath -Path $BuildDefaultsPath
}
$buildDefaults = Get-BuildDefaults -Path $buildDefaultsFile

$defaultAssetNum = Get-DefaultValue -Defaults $buildDefaults -Key "HAKO_DATA_MAX_ASSET_NUM"
$defaultServiceMax = Get-DefaultValue -Defaults $buildDefaults -Key "HAKO_SERVICE_MAX"
$defaultRecvEventMax = Get-DefaultValue -Defaults $buildDefaults -Key "HAKO_RECV_EVENT_MAX"
$defaultServiceClientMax = Get-DefaultValue -Defaults $buildDefaults -Key "HAKO_SERVICE_CLIENT_MAX"
$defaultClientNameLenMax = Get-DefaultValue -Defaults $buildDefaults -Key "HAKO_CLIENT_NAMELEN_MAX"
$defaultServiceNameLenMax = Get-DefaultValue -Defaults $buildDefaults -Key "HAKO_SERVICE_NAMELEN_MAX"
$defaultChannelMax = Get-DefaultValue -Defaults $buildDefaults -Key "HAKO_PDU_CHANNEL_MAX"

$effectiveAssetNum = Get-EffectiveAssetNum -Value $AssetNum -DefaultValue $defaultAssetNum
$effectiveServiceMax = Get-EffectivePositiveInt -Value $ServiceMax -EnvName "SERVICE_MAX" -DefaultValue $defaultServiceMax
$effectiveRecvEventMax = Get-EffectivePositiveInt -Value $RecvEventMax -EnvName "RECV_EVENT_MAX" -DefaultValue $defaultRecvEventMax
$effectiveServiceClientMax = Get-EffectivePositiveInt -Value $ServiceClientMax -EnvName "SERVICE_CLIENT_MAX" -DefaultValue $defaultServiceClientMax
$effectiveClientNameLenMax = Get-EffectivePositiveInt -Value $null -EnvName "CLIENT_NAMELEN_MAX" -DefaultValue $defaultClientNameLenMax
$effectiveServiceNameLenMax = Get-EffectivePositiveInt -Value $null -EnvName "SERVICE_NAMELEN_MAX" -DefaultValue $defaultServiceNameLenMax
$effectiveChannelMax = Get-EffectivePositiveInt -Value $ChannelMax -EnvName "CHANNEL_MAX" -DefaultValue $defaultChannelMax

Write-Host "ASSET_NUM is $effectiveAssetNum"
Write-Host "SERVICE_MAX is $effectiveServiceMax"
Write-Host "RECV_EVENT_MAX is $effectiveRecvEventMax"
Write-Host "SERVICE_CLIENT_MAX is $effectiveServiceClientMax"
Write-Host "CLIENT_NAMELEN_MAX is $effectiveClientNameLenMax"
Write-Host "SERVICE_NAMELEN_MAX is $effectiveServiceNameLenMax"
Write-Host "CHANNEL_MAX is $effectiveChannelMax"
Write-Host "Build defaults   : $buildDefaultsFile"
Write-Host "Repository root : $repoRoot"
Write-Host "Build directory : $buildDirPath"
Write-Host "Configuration   : $Configuration"
Write-Host "Generator       : $(if ([string]::IsNullOrWhiteSpace($Generator)) { 'CMake auto-detect' } else { $Generator })"
Write-Host "Platform        : $Platform"

if ($Clean) {
    if (Test-Path -LiteralPath $buildDirPath) {
        Write-Host "Cleaning build directory: $buildDirPath"
        Remove-Item -LiteralPath $buildDirPath -Recurse -Force
    }
    return
}

New-Item -ItemType Directory -Path $buildDirPath -Force | Out-Null

$configureArgs = @(
    "cmake",
    "-S", $repoRoot,
    "-B", $buildDirPath
)
if (-not [string]::IsNullOrWhiteSpace($Generator)) {
    $configureArgs += @("-G", $Generator)
}
if (
    [string]::IsNullOrWhiteSpace($Generator) -or
    $Generator.StartsWith("Visual Studio", [System.StringComparison]::OrdinalIgnoreCase)
) {
    $configureArgs += @("-A", $Platform)
}
$configureArgs += @(
    "-DHAKO_CLIENT_OPTION_FILEPATH=$cmakeOptionFile",
    "-DHAKO_BUILD_DEFAULTS_FILE=$buildDefaultsFile",
    "-DHAKO_WIN32_SHARED_LIBS=ON",
    "-DHAKO_DATA_MAX_ASSET_NUM=$effectiveAssetNum",
    "-DHAKO_SERVICE_MAX=$effectiveServiceMax",
    "-DHAKO_RECV_EVENT_MAX=$effectiveRecvEventMax",
    "-DHAKO_SERVICE_CLIENT_MAX=$effectiveServiceClientMax",
    "-DHAKO_CLIENT_NAMELEN_MAX=$effectiveClientNameLenMax",
    "-DHAKO_SERVICE_NAMELEN_MAX=$effectiveServiceNameLenMax",
    "-DHAKO_PDU_CHANNEL_MAX=$effectiveChannelMax"
)
if (-not [string]::IsNullOrWhiteSpace($InstallPrefix)) {
    $configureArgs += "-DCMAKE_INSTALL_PREFIX=$(Resolve-FullPath -Path $InstallPrefix)"
}
if (-not [string]::IsNullOrWhiteSpace($CoreConfigInstallDir)) {
    $configureArgs += "-DHAKO_CORE_CONFIG_INSTALL_DIR=$(Resolve-FullPath -Path $CoreConfigInstallDir)"
}
if (-not [string]::IsNullOrWhiteSpace($PythonInstallDir)) {
    $configureArgs += "-DHAKO_PYTHON_INSTALL_DIR=$(Resolve-FullPath -Path $PythonInstallDir)"
}
if (-not [string]::IsNullOrWhiteSpace($PythonExecutable)) {
    $configureArgs += "-DHAKO_PYTHON_EXECUTABLE=$(Resolve-FullPath -Path $PythonExecutable)"
}
if (-not [string]::IsNullOrWhiteSpace($PythonBindingMode)) {
    $configureArgs += "-DHAKO_PYTHON_BINDING_MODE=$PythonBindingMode"
}
if (-not [string]::IsNullOrWhiteSpace($PythonWithSoabi)) {
    $configureArgs += "-DHAKO_PYTHON_WITH_SOABI=$PythonWithSoabi"
}
if (-not [string]::IsNullOrWhiteSpace($CallbackAssetsShared)) {
    $configureArgs += "-DHAKO_CALLBACK_ASSETS_SHARED=$CallbackAssetsShared"
}
if (-not [string]::IsNullOrWhiteSpace($CoreShared)) {
    $configureArgs += "-DHAKO_CORE_SHARED=$CoreShared"
}
if (-not [string]::IsNullOrWhiteSpace($EnableGTest)) {
    $configureArgs += "-DHAKO_ENABLE_GTEST=$EnableGTest"
}
if (-not [string]::IsNullOrWhiteSpace($CoreMmapPath)) {
    $configureArgs += "-DHAKO_CORE_MMAP_PATH=$(Resolve-FullPath -Path $CoreMmapPath)"
}
$configureArgs += Split-Flags -Flags $EnableHakoTimeMeasureFlag
$configureArgs += Split-Flags -Flags $BuildCFlags
Invoke-Checked -Command $configureArgs

Invoke-Checked -Command @(
    "cmake",
    "--build", $buildDirPath,
    "--config", $Configuration,
    "--target", "ALL_BUILD"
)

Write-Host ""
Write-Host "Build completed successfully."
Write-Host "Artifacts are under: $buildDirPath"

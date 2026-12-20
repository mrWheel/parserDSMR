# Code review
<!--
fileVersion: [2] - 20-12-2026 - 11:48
-->

## Findings

### 1. [High] Compatibility mode accepts Belgian versions from other protocol families

[`sameFamilyVersion()`](components/parserDSMR/src/dsmr_profile.c#L1027-L1038) only checks a version's first character and length. As a result, `be.emucs.1.x` with `acceptUnknownMinorVersion` also accepts `59999`, for example, even though only unknown minor versions with the same `502` prefix are compatible. A syntactically valid but semantically incorrect telegram is therefore decoded using the selected Belgian profile's field schema.

Compare versions using an explicit family prefix, or add a verified prefix/minor rule to each profile. Add a negative test using the same length with a different prefix.

### 2. [High] `dsmrParserApplyConfig()` allows reentrant modification from an event callback

[`dsmrParserApplyConfig()`](components/parserDSMR/src/dsmr_parser.c#L600-L629) does not check `parser->inCallback` before `applyConfigToParser()` reinitializes buffers, tables, the profile, and the framing state. Other mutating operations do perform this check, and the public API prohibits this call from the parser's own callback.

If the callback applies a configuration, the remainder of the active `Feed` call can continue with a different profile and new framing state while the current result still references the same workspace. Return `DSMR_ERR_REENTRANT_CALL` before configuration validation or modification occurs, and test this from both telegram and diagnostic events.

### 3. [Medium] Custom profiles are not fully validated

[`resolveProfile()`](components/parserDSMR/src/dsmr_parser.c#L151-L188) only checks a handful of strings for a custom profile. A profile with `fieldBlockCount > 0` and `fieldBlocks == NULL`, empty or invalid block entries, an oversized `profileId`, or an `autoProfiles` table of the wrong length can initialize successfully. During reception, this can cause a null-pointer or out-of-bounds access in profile resolution or field lookup.

Validate all structural invariants of custom profiles during `Init` and `ApplyConfig`, so invalid input returns `DSMR_ERR_INVALID_CONFIG` instead of crashing later.

### 4. [Medium] Arduino reports TX/RX inversion as one combined status

The [Arduino UART adapter](src/dsmr_uart_arduino.cpp#L149-L170) uses the same `invertApplied` value for both directions. With only `invertTx` enabled, `setTxInvert(true) && false` is therefore always `false`, even if the operation succeeded. When both inversions are requested, a failed TX or RX setting is also reported as the status of both fields.

Store separate `invertRxApplied` and `invertTxApplied` results and return them for the corresponding `optionState` fields. Add adapter tests for RX-only, TX-only, both succeeding, and one failed setting.

### 5. [Medium] Time zone offsets are accepted outside ISO 8601 ranges

The [timestamp parser](components/parserDSMR/src/dsmr_value.c#L318-L345) accepts offsets such as `+9966`; hours are never restricted to 23 and minutes are never restricted to 59. A missing or invalid time zone setting can therefore still produce `valid == true`.

Validate offset hours and minutes immediately after reading the digits, and add cases for 24 hours, 60 minutes, and characters that do not match the expected syntax.

## Validation performed

- Host tests run with `-Wall -Wextra -Wpedantic -Werror`, AddressSanitizer, and UndefinedBehaviorSanitizer.
- Result: `2161 checks, 0 failures`.
- The existing test suite does not specifically cover these findings.

## Overall assessment

The core parser, framing, and memory layout are generally clear and work for the current fixtures. The main risks are in compatibility resolution, reentrancy during runtime configuration, and extension-point validation; these deserve additional tests before the public API is expanded further.

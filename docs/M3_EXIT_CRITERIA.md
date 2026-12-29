# M3 Exit Criteria — File Intelligence and Format Detection

## Definition

M3 determines what a file is from its content, never from its name or declared media type, and gives unknown and damaged files a clear answer. [`ROADMAP.md`](ROADMAP.md#8-m3--file-intelligence-and-format-detection) is the authority for this definition. The matching requirements are FR-021 to FR-024 in [`REQUIREMENTS.md`](REQUIREMENTS.md#33-file-identification-and-classification).

### Earlier definitions

| Roadmap | M3 meant | What happened to it |
|---|---|---|
| `aa36b14` (2026-11-29) to `f6a7b0f` (2026-12-01) | Intelligence Engine Foundation: processing contracts and orchestration | Replaced on 2026-12-03 when commit `7454188` renumbered the milestones. It is not an M3 requirement. The working formats got their contracts with the features that use them: extraction in M4 and M5, transformations in M6, the operation lifecycle in M7, and AI analysis in M8. |
| `7454188` (2026-12-03) | File Intelligence and Format Detection, as a list of planned capabilities | Same milestone as today. Commit `26518cf` replaced the plan with the delivered scope later that day. The table below accounts for each planned item. |
| `26518cf` (2026-12-03) to now | File Intelligence and Format Detection | Current definition |

| Planned on 2026-12-03 | Now |
|---|---|
| Signature detection | Criteria 1 and 2 |
| Extension and MIME consistency checks | The extension is compared with the content (criterion 6). The declared media type is stored and returned next to the detected one, and nothing relies on it. |
| Supported-format registry | `DetectedFileFormat` lists every answer of the detector. |
| Explicit unsupported-format results | Criterion 4 |
| Adapter selection | Belongs to the extraction and transformation features (M4 to M6) |
| Detection confidence and diagnostics | Dropped from the scope. Detection follows fixed rules and gives one answer, so there is no confidence to report. |
| Content validation boundaries | Detection recognizes a format. The extractors validate the content (M4 and M5). |

## Verdict rule

- A criterion is **PASS** when every listed test passes in CI on the commit under review. A skipped, missing, or failing test makes it **FAIL**.
- M3 is **PASS** when all criteria pass, the change is reviewed independently and merged to `main`, CI passes on the merge commit, and the milestone is accepted.

## Criteria

Services are in `backend/app/services/`. Unit tests are in `tests/unit/test_file_format_detection.py` unless another file is named.

| # | Requirement | Implementation | Tests |
|---|---|---|---|
| 1 | **Content decides.** The name, extension, and declared media type never change the detected format. | `file_format_detection.py` | `test_detects_docx_from_package_contents_not_filename_or_extension`; `test_pdf_detection_ignores_filename_extension` in `test_pdf_extraction.py`; `test_hostile_or_unknown_content_is_registered_as_what_it_is` in `tests/integration/test_registration_quarantine_integration.py` |
| 2 | **Signatures.** PDF, ZIP, PNG, JPEG, and GIF are recognized. Partial, wrong, and displaced signatures are not. | `file_format_detection.py` | `test_each_format_is_identified_by_its_signature`, `test_partial_wrong_or_displaced_signatures_are_not_matched` |
| 3 | **A PDF inside another file is not a PDF.** An archive, image, or program that contains a PDF keeps its own format, and so does text that only mentions PDF markers. A complete PDF that starts anywhere in the first kilobyte is still a PDF. Behind other bytes, the markers are not enough: the end must have the structure of a PDF, and it must lead to the cross-references, or an object must follow the header. Comments and white space before the first object may have any length. The search reads a fixed amount, whatever the size of the file. | `file_format_detection.py`, `file_signatures.py` | `test_pdf_marker_inside_another_format_does_not_make_it_a_pdf`, `test_text_about_pdf_files_is_text`, `test_complete_pdf_after_leading_junk_is_still_a_pdf`, `test_real_pdf_may_start_anywhere_in_the_first_kilobyte`, `test_real_pdf_that_starts_after_the_first_kilobyte_is_not_a_pdf`, `test_pdf_with_a_long_comment_before_its_first_object_is_a_pdf`, `test_nothing_before_the_first_object_is_too_long`, `test_marker_with_a_wrong_position_and_no_object_is_not_a_pdf`, `test_wrong_position_and_first_object_that_crosses_4_kib_is_a_pdf`, `test_wrong_position_needs_an_object_that_starts_in_the_first_4_kib`, `test_wrong_position_needs_an_opening_that_ends_in_the_first_5_kib`, `test_position_must_lead_to_cross_references_in_the_2_kib_read_there`, `test_end_must_be_complete_in_the_last_kilobyte`, `test_searching_for_a_displaced_pdf_reads_a_bounded_part`, `test_following_the_stored_position_reads_a_bounded_part` |
| 4 | **Unknown formats.** Unrecognized binary content is reported as `unknown`, not as an error or a guess. The detector also answers `unknown` for an empty file, and registration stores `empty`. | `file_format_detection.py`, `file_classification.py` | `test_empty_and_binary_files_are_not_misidentified_as_text`, `test_text_that_ends_inside_a_character_is_not_text`; the `mystery.bin` case of the integration test in criterion 1 |
| 5 | **Damaged and hostile files.** They get an answer and never an unexpected error. A damaged Office package is a plain `zip`. Reading package metadata is bounded, and only the two compression methods that Office packages allow are opened. | `file_format_detection.py`, `zip_archive_safety.py` | `test_damaged_or_hostile_package_is_reported_as_a_plain_zip`, `test_package_metadata_with_a_nonstandard_compression_is_not_opened`, `test_random_damage_never_raises_and_the_answer_is_repeatable`, `test_unreadable_file_is_a_structured_error`; `test_unsupported_formats_are_rejected_before_xlsx_operation_persistence` in `tests/integration/test_xlsx_processing_integration.py` |
| 6 | **Classification.** Every registered file gets a format, a category, and a warning when its extension contradicts its content. Ordinary text is not mistaken for a binary format. | `file_classification.py`, `file_signatures.py` | `test_file_classification.py` |
| 7 | **Office packages.** DOCX and XLSX are told apart from other ZIP files by their content types and relationships. XLSM, XLTX, and XLSB are named but not supported. | `file_format_detection.py` | `test_arbitrary_zip_remains_zip`, `test_zip_with_docx_named_parts_but_wrong_content_type_remains_zip`; `test_detection_distinguishes_xlsx_from_arbitrary_zip_and_docx` and `test_rejects_xlsm_xltx_and_xlsb_packages` in `test_xlsx_extraction.py` |

## Known limits

- Recognizing a format does not mean that it can be extracted.
- A file that starts with `%PDF-` is a PDF by its signature, even if the rest is damaged or text. The PDF extractor then rejects it.
- A text file that quotes a complete PDF, from its header to its end marker, near the start and the end of the file is reported as PDF. PDF readers also open such a file.
- A PDF behind leading junk whose `startxref` number is wrong is recognized only if its first object starts within the first 4 KiB of the file. The version must be alone on its line except for a comment, and the opening of the object (number, generation, `obj`, and the start of its value) must be complete within the first 5 KiB, because comments of any length may stand between these parts. A correct number has none of these limits; the cross-references must only open within the 2 KiB read at that position.
- The PDF library cannot extract every PDF behind leading junk, because the junk moves the positions stored in the file. Such a file is recognized, and extraction reports a structured error.
- Text is recognized from the first kilobyte. A file with text at the start and binary data after it is reported as text. The text extractor then rejects it.
- Text in an encoding other than UTF-8 or UTF-16 with a byte order mark is `unknown`.
- HEIF and AVIF images are `unknown`.
- The format is stored at registration. Files that were identified before this change keep their old answer, because `inspect_registered_files` examines only files without one. The extractors check the content themselves and do not use the stored format.

## Evidence

A commit cannot contain the result of its own CI run. The pull request that adds this file names its head commit, the CI run, and the test totals. The `backend` CI job runs every test listed here.

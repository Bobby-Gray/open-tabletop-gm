# Import a module and resume an interrupted import

Ask the player for the file and campaign name. Use the launcher for each command. Begin by reading the import's progress and source summary. On exit 3 for PDF or Word, follow `references/setup.md` and retry the same import command after approval.

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/import_campaign.py "BOOK" --campaign "NAME" --progress
python3 -B "<plugin-root>/scripts/gm.py" scripts/import_campaign.py "BOOK" --campaign "NAME" --info
```

Campaign imports cache extracted text and numbered chunks in the active scope. UTF-8 and Unicode byte-order marks are recognized. If decoding fails, ask for the book’s original encoding and pass it on the first steps (for example, `--encoding gb18030` through `--prepare`). Later steps reuse the recorded choice; a different source file cannot inherit completed chapters.

**Choose the model once per import.** On a new import already on Carbon, proceed. On another known model, suggest the player can switch to Carbon once. Wait if they choose to switch. If they choose their current model, continue immediately. Record the host's exact model ID, including its tier suffix. Use `inherit` if the player chooses their current session and the host omits its ID. Use that selection for every chunk and any background story work.

**Resume from the saved decision.** If both model IDs are known and differ, pause before reading the next chunk. Ask the player to switch back and wait for confirmation. Resume at `next_chunk`. For a concrete saved ID, pass the current host ID as `CHOSEN_MODEL` on each command, or the player's confirmed selection when the host omits it. A mismatch stops the command before it releases the chunk or changes progress. For a saved `inherit`, resume in the session the player confirms and keep passing `--model inherit`, including when the host later reports an ID.

```bash
python3 -B "<plugin-root>/scripts/gm.py" scripts/import_campaign.py "BOOK" --campaign "NAME" --prepare --model "CHOSEN_MODEL"
```

1. Use `next_chunk` and `total_chunks` from progress to plan the entire source. For each pending chunk, read its text using `--chunk N`. Record NPCs, locations, factions, beats, consequences and ending information. Merge additions under stable chapter IDs so a retry can reuse existing text. Check the PDF extraction warning if the multi-column reader is unavailable.
2. Write each chapter at `source/<id>.md`, its index row in `source-index.draft.md`, and the matching chapter ID and source reference in `arc.md` (use `templates/arc.md`). Keep a short overview in `world.md`, detailed nodes in `world-nodes.md`, NPC lists in `npcs.md` / `npcs-full.md`, and only the active chapter pointer and next beat in `state.md`.
3. After the writes succeed, mark that chunk complete with every chapter it covers. A multi-chunk chapter retains one file. On interruption read progress and continue from the first pending chunk. Verify that the final chunk and its consequences made it into the campaign.

   ```bash
   python3 -B "<plugin-root>/scripts/gm.py" scripts/import_campaign.py "BOOK" --campaign "NAME" --chunk 0 --model "CHOSEN_MODEL"
   python3 -B "<plugin-root>/scripts/gm.py" scripts/import_campaign.py "BOOK" --campaign "NAME" --complete 0 --chapter 1.1 --model "CHOSEN_MODEL"
   ```

4. After **all** chunks are complete, publish. Resolve any missing, orphaned, mismatched or oversized chapter reported by the validator across the arc, chapter files and draft index. When a split changes a previously completed chunk’s chapter IDs, update its mapping with `scripts/import_campaign.py "BOOK" --campaign "NAME" --complete 5 --remap --chapter 1.1a --chapter 1.1b --model "CHOSEN_MODEL"`. Then retry publication. The final index becomes visible after validation. Confirm the playable starting state with the table. During play read only the active chapter.

   ```bash
   python3 -B "<plugin-root>/scripts/gm.py" scripts/import_campaign.py "BOOK" --campaign "NAME" --publish --model "CHOSEN_MODEL"
   python3 -B "<plugin-root>/scripts/gm.py" scripts/corpus_check.py --campaign "NAME"
   ```


---
name: index_excerpts
description: Use when selecting document excerpts, indexing or updating excerpts in Elasticsearch through MCP, searching indexed materials, verifying source locations, or synchronizing excerpt paths.
---

# Skill: Index Excerpts

## Purpose

Select useful source excerpts and maintain their metadata
in Elasticsearch through the MCP tools.

## Procedure

### 1. Identify the requested scope

- Index only documents explicitly requested by the user.
- Do not index unrelated documents.
- Do not index empty files.
- Check indexing_status in catalog.json.

### 2. Read the source document

- Read the selected document using cat.
- Read its catalog entry.
- Obtain:
  document_id,
  current_path,
  title,
  category,
  content_hash.

- Verify that the file content matches content_hash.

### 3. Select excerpts

- Select meaningful, non-empty passages.
- Preserve the exact original text.
- Determine start_line and end_line using 1-based inclusive numbering.
- Do not invent or paraphrase the source text.
- A short document may be indexed as one complete excerpt.
- Split longer documents into useful passages where appropriate.

### 4. Write through MCP

Use upsert_excerpt with:

- document_id
- current_path
- title
- category
- content_hash
- start_line
- end_line
- text

Requirements:

- text must exactly match the specified source lines.
- Use the existing document_id.
- Keep the same excerpt identity when indexing the same document version and line range.
- Do not bypass MCP with a direct Elasticsearch call.

### 5. Verify indexing

- Check the MCP result.
- Do not mark a document as indexed if the operation failed.
- Search for a representative term using search_excerpts.
- Verify that the returned excerpt points to the correct source.
- Open the original file with cat when necessary.

### 6. Update catalog.json

Never modify catalog.json using write.

After each successful MCP upsert:
- Read excerpt_id from the MCP response.
- Call update_document_catalog.
- Pass document_id.
- Pass indexing_status="needs_sync".
- Pass excerpt_id, start_line and end_line.

This records each successfully indexed excerpt
without overwriting existing catalog records.

After all requested excerpts have been written
successfully and verified through search_excerpts:
- Call update_document_catalog again.
- Pass indexing_status="indexed".
- Do not pass excerpt fields in this final call.

If any MCP operation fails:
- Keep indexing_status="needs_sync".
- Preserve successfully recorded excerpts.
- Report the partial result.
- Never claim that indexing is complete.

### 7. Handle moves and updates

- When an indexed document moves, preserve document_id and content_hash.
- Update current_path in Elasticsearch using upsert_excerpt.
- Preserve the same excerpt ranges and identities.
- Update catalog.json only after the corresponding operation succeeds.
- On an indexing or synchronization error, mark the document as needing synchronization.
- Do not silently claim that the catalog and Elasticsearch are consistent.

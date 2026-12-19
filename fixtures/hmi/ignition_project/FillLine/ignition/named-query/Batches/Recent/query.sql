SELECT b.batch_id, b.batch_count
FROM batches b
JOIN lines l ON l.id = b.line
WHERE b.line = :line

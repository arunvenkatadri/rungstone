-- log one batch
INSERT INTO batches (line, batch_count, note)
VALUES (:line, :count, 'manual reset: no :param here')

-- A stable citation can be used by multiple messages while preserving each audit link.
ALTER TABLE citations DROP CONSTRAINT citations_pkey;
ALTER TABLE citations ADD PRIMARY KEY (id, message_id);

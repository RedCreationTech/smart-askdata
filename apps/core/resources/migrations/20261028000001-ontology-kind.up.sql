ALTER TABLE sm_object DROP CONSTRAINT sm_object_kind_check;
--;;

ALTER TABLE sm_object
  ADD CONSTRAINT sm_object_kind_check
  CHECK (kind IN (
    'dataset',
    'relationship',
    'dimension',
    'metric',
    'entity',
    'entity_relationship',
    'action'
  ));

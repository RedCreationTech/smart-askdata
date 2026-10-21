(ns hongchuang.askdata.web.middleware.formats
  (:require
    [luminus-transit.time :as time]
    [muuntaja.core :as m])
  (:import
    (com.fasterxml.jackson.core StreamReadConstraints)))

;; Jackson 2.15+ 默认单个字符串最长 2000 万字符; 知识库上传的文件以 base64 放在 JSON 里 (20 MB 文件约 2700 万字符),
;; 放宽到 4000 万。须在下面创建 muuntaja 实例 (新建 ObjectMapper) 之前执行。
(StreamReadConstraints/overrideDefaultStreamReadConstraints
  (-> (StreamReadConstraints/builder) (.maxStringLength 40000000) (.build)))

(def instance
  (m/create
    (-> m/default-options
        (update-in
          [:formats "application/transit+json" :decoder-opts]
          (partial merge time/time-deserialization-handlers))
        (update-in
          [:formats "application/transit+json" :encoder-opts]
          (partial merge time/time-serialization-handlers)))))

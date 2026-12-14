// Dữ liệu một video: app Marketing chỉ cần sinh file JSON này rồi gọi render.mjs.
export type Clip = {
  src: string; // đường dẫn trong public/ (vd "clips/1.mp4") hoặc URL http(s)
  start: number; // giây bắt đầu cắt trong clip gốc
  len: number; // số giây lấy
  text: string; // phụ đề / chữ trên màn hình của cảnh này
};

export type VideoProps = {
  hook: string; // câu móc 3 giây đầu
  clips: Clip[];
  product?: {name: string; price?: string; note?: string; showInClip?: number};
  cta: string; // câu kêu gọi ở cảnh cuối
  phone: string; // số Zalo / gọi
  web: string;
  brand: {red: string; navy: string; name: string; tagline: string};
  logo: string; // file trong public/
  keepSound: boolean; // giữ tiếng gốc của clip (lời thoại Flow)
  music?: string; // file nhạc trong public/ (tùy chọn)
  musicVolume?: number; // 0..1, mặc định 0.12
  transition: 'fade' | 'cut';
  endSeconds?: number; // độ dài cảnh cuối, mặc định 3
};

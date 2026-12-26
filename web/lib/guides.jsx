import SessionLink from '../components/SessionLink';
import Link from 'next/link';
export const guides = [
  { slug: 'bat-dau', title: 'Bắt đầu', content: (<section id="bat-dau" className="workspace-card" aria-labelledby="start-heading">
      <h2 id="start-heading">Bắt đầu với hệ thống</h2>
      <ol>
        <li><Link href="/demo">Xem demo mô phỏng</Link> để hiểu tìm kiếm, tư vấn và duyệt kết quả.</li>
        <li>Khi được cấp lời mời, <Link href="/staff/accept">xác minh lời mời</Link> và đăng nhập. Owner và người phụ trách tích hợp chuẩn bị quyền dữ liệu và ánh xạ tin đăng.</li>
        <li><SessionLink plainWhenSignedOut href="/onboarding">Mở checklist và hướng dẫn thiết lập</SessionLink>. Tour có thể bỏ qua, tiếp tục hoặc làm lại; hoàn tất tour không kích hoạt kỳ trả phí.</li>
        <li>Dùng khóa sandbox được cấp và dữ liệu tổng hợp để thử tải tin → tìm kiếm → phân tích có xác nhận → đọc kết quả → kiểm tra usage.</li>
        <li>Chỉ dùng dữ liệu thật sau khi quyền dữ liệu, cấu hình nhà cung cấp và sẵn sàng kinh doanh được xác minh. Thanh toán đầu tiên và kích hoạt là hai bước riêng.</li>
      </ol>
    </section>) },
  { slug: 'chu-dai-ly', title: 'Chủ đại lý và quản trị', content: (<section id="chu-dai-ly" className="workspace-card" aria-labelledby="owner-heading">
        <h2 id="owner-heading">Chủ đại lý và quản trị</h2>
        <p><SessionLink plainWhenSignedOut href="/workspace">Tổng quan dịch vụ</SessionLink> hiển thị không gian đang chọn, giới hạn và số dư thực tế.</p>
        <ul>
          <li><SessionLink plainWhenSignedOut href="/workspace/team">Đội ngũ</SessionLink>: mời và quản lý quyền theo vai trò; Admin không thể tự nâng quyền thanh toán.</li>
          <li><SessionLink plainWhenSignedOut href="/workspace/ai">Chính sách AI</SessionLink>: chọn trong cấu hình được phê duyệt; không tự thay mô hình nhà cung cấp hoặc tăng quota trả phí.</li>
        </ul>
      </section>) },
  { slug: 'tich-hop', title: 'Tích hợp API', content: (<section id="tich-hop" className="workspace-card" aria-labelledby="developer-heading">
        <h2 id="developer-heading">Người tích hợp API</h2>
        <p>Gọi <code>/api/public/v1</code> từ backend đại lý bằng Bearer key. Không gian dữ liệu được xác định từ khóa; không truyền tenant ID để chọn đại lý khác.</p>
        <ol>
          <li>Đồng bộ tin theo ID nguồn, dùng phiên bản hiện hành khi cập nhật.</li>
          <li>Tìm theo dữ kiện cấu trúc; không gọi AI ngầm.</li>
          <li>Xác nhận phân tích, giữ Idempotency-Key và ID công việc qua retry hoặc restart.</li>
          <li>Poll kết quả, kiểm tra trạng thái sổ cái và duyệt bản nháp trước khi gửi khách.</li>
        </ol>
        <p className="workspace-muted">Tài liệu và chuẩn tích hợp API đang trong quá trình chuẩn bị.</p>
      </section>) },
  { slug: 'chuyen-vien', title: 'Chuyên viên', content: (<section id="chuyen-vien" className="workspace-card" aria-labelledby="sales-heading">
        <h2 id="sales-heading">Chuyên viên trong demo tham chiếu</h2>
        <p><SessionLink plainWhenSignedOut href="/staff/chat">Mở cuộc tư vấn được phân công</SessionLink>, xác nhận nhu cầu và kiểm tra dữ kiện trước khi tìm kiếm.</p>
        <p>Ở chế độ đại lý, AI không tự chạy theo tin nhắn. Xem phiên bản đầu vào, kho và chính sách, rồi xác nhận khả năng sử dụng một action. Kết quả là bản nháp; chuyên viên duyệt trước khi phát hành.</p>
        <p><SessionLink plainWhenSignedOut href="/staff/usage">Xem mức sử dụng cá nhân</SessionLink>. Nếu không có quyền hoặc capacity, tiếp tục trao đổi và kiểm tra dữ kiện thủ công.</p>
        <p className="workspace-muted">Đại lý tích hợp vẫn giữ frontend, danh tính người dùng cuối và quy trình duyệt của mình. Giao diện này minh họa luồng tham chiếu.</p>
      </section>) },
  { slug: 'su-dung', title: 'Action và số dư', content: (<section id="su-dung" className="workspace-card" aria-labelledby="usage-heading">
      <h2 id="usage-heading">Action và số dư</h2>
      <p><SessionLink plainWhenSignedOut href="/workspace">Tổng quan usage trong workspace</SessionLink> phân biệt đã dùng, đang giữ và còn khả dụng. Tìm kiếm cấu trúc không trừ action. Một phân tích AI thành công, hợp lệ và có kết quả sử dụng được mới ghi nhận một action.</p>
      <p>Replay đúng công việc không trừ thêm. RESERVED và UNKNOWN vẫn giữ capacity; UNKNOWN không phải thất bại chắc chắn và không được tự gọi lại nhà cung cấp. Luân chuyển khóa không tạo hạn mức mới cho nhóm khóa.</p>
    </section>) },
  { slug: 'thanh-toan', title: 'Thanh toán và kích hoạt', content: (<section id="thanh-toan" className="workspace-card" aria-labelledby="billing-heading">
      <h2 id="billing-heading">Thanh toán và kích hoạt</h2>
      <p><Link href="/pricing">Xem gói dịch vụ</Link>, rồi dùng <SessionLink plainWhenSignedOut href="/workspace/billing">trang thanh toán</SessionLink> với quyền phù hợp. Phương thức thanh toán áp dụng chuyển khoản ngân hàng với đối soát xác minh.</p>
      <p>Ảnh chuyển khoản hoặc trang báo thành công không chứng minh tiền đã nhận. Người có trách nhiệm xác minh khoản thu độc lập. Khoản thu đầu tiên chờ xác nhận readiness; Owner thực hiện kích hoạt riêng để bắt đầu kỳ 30 ngày và allowance cùng lúc.</p>
      <p>Hủy gia hạn không làm mất kỳ đã trả. Gia hạn sớm chờ mốc kỳ hiện tại kết thúc; gói bổ sung cần kỳ cơ sở đang hoạt động và không tạo kỳ mới. Số tiền và quyền lợi lấy từ phiên bản báo giá, không từ một bộ đếm có thể sửa.</p>
    </section>) },
  { slug: 'du-lieu', title: 'Xuất dữ liệu và đóng dịch vụ', content: (<section id="du-lieu" className="workspace-card" aria-labelledby="data-heading">
      <h2 id="data-heading">Xuất dữ liệu và đóng dịch vụ</h2>
      <p>Owner vào <SessionLink plainWhenSignedOut href="/workspace/offboarding">xuất dữ liệu và đóng dịch vụ</SessionLink>, xác nhận mật khẩu hiện hành và tải bản xuất riêng. Link tải ngắn hạn chỉ dành cho người được phép, không phải link chia sẻ công khai.</p>
      <p>Lịch kỹ thuật tính từ cuối kỳ đã trả: đến ngày 7 tiếp tục công việc thủ công hiện có; đến ngày 30 đọc và tự xuất; ngày 30–60 chỉ hỗ trợ xuất theo yêu cầu Owner với quyền hỗ trợ ngắn hạn; từ ngày 60 mới đủ điều kiện xem xét xóa. Quyền thanh toán của Owner được xử lý riêng.</p>
      <p>Đủ điều kiện không đồng nghĩa tự xóa. Chính sách, nghĩa vụ lưu giữ và vận hành được thực hiện theo quy định; dữ liệu tài chính được tách biệt an toàn khỏi dữ liệu tư vấn.</p>
    </section>) },
  { slug: 'tro-giup', title: 'Xử lý tình huống', content: (<section id="tro-giup" className="workspace-card" aria-labelledby="help-heading">
      <h2 id="help-heading">Xử lý tình huống thường gặp</h2>
      <dl className="hm-help">
        <dt>Không mở được một màn hình?</dt><dd>Kiểm tra phiên đăng nhập, không gian và quyền hiện hành. Không đổi tenant ID hoặc dùng khóa khác để vượt quyền.</dd>
        <dt>409: dữ liệu hoặc phiên bản đã thay đổi?</dt><dd>Đọc lại nguồn và số dư trước khi xác nhận lại. Không tạo request key mới để né xung đột của một yêu cầu đang chưa rõ kết quả.</dd>
        <dt>429: quá nhiều yêu cầu?</dt><dd>Tôn trọng Retry-After và giảm nhịp gọi. Không gửi lại dồn dập.</dd>
        <dt>Công việc đang UNKNOWN?</dt><dd>Giữ ID công việc, kiểm tra trạng thái và nhờ người vận hành đối soát. Không chạy phân tích thay thế tự động.</dd>
      </dl>
      <div className="workspace-actions"><Link href="/for-agencies">Quay lại giới thiệu hệ thống</Link></div>
    </section>) },
];
export const guideItems = guides.filter(({slug}) => slug !== 'tich-hop').map(({slug,title}) => ({slug,title}));

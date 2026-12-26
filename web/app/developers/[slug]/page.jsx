import SessionLink from '../../../components/SessionLink';
import Link from 'next/link';
import { notFound } from 'next/navigation';
import contract from '../../../public/contracts/homematch-v1.openapi.json';
import DocumentationShell from '../../../components/DocumentationShell';
import { apiItems, endpointGroups } from '../../../lib/api-reference';

export function generateStaticParams() {return apiItems.map(({slug})=>({slug}));}
export async function generateMetadata({params}) {const {slug}=await params;return {title:`${apiItems.find(item=>item.slug===slug)?.title || 'API'} — HomeMatch API v1`};}
function schemaName(value) {
  if(!value) return '—';
  if(value.$ref) return value.$ref.split('/').at(-1);
  if(value.anyOf) return value.anyOf.map(schemaName).join(' | ');
  if(value.type==='array') return `${schemaName(value.items)}[]`;
  return value.enum ? value.enum.join(' | ') : value.type || 'object';
}
function resolve(value) {return value?.$ref ? contract.components.schemas[value.$ref.split('/').at(-1)] : value;}
function SchemaTable({schema}) {
  const data=resolve(schema);
  if(!data?.properties) return <p>Kiểu dữ liệu: <code>{schemaName(schema)}</code>. Xem schema đầy đủ trong OpenAPI.</p>;
  return <div className="hm-api-table-wrap"><table className="hm-api-table"><caption>Trường của {schemaName(schema)}</caption><thead><tr><th>Trường</th><th>Kiểu</th><th>Bắt buộc</th></tr></thead><tbody>{Object.entries(data.properties).map(([name,value])=><tr key={name}><td><code>{name}</code>{value.description && <p>{value.description}</p>}</td><td>{schemaName(value)}</td><td>{data.required?.includes(name)?'Có':'Không'}</td></tr>)}</tbody></table></div>;
}
export default async function ApiArticle({params}) {
  const {slug}=await params; const item=apiItems.find(value=>value.slug===slug); if(!item) notFound();
  const endpoints=Object.entries(contract.paths).filter(([path])=>endpointGroups[slug]?.some(prefix=>path.startsWith(`/api/public/v1${prefix}`)));
  return <DocumentationShell api title={item.title} items={apiItems} toc={[{id:'guide',title:'Hướng dẫn'},{id:'reference',title:'Tham chiếu hợp đồng'}]}>
    <section id="guide">
      {slug==='authentication' && <><h2>Gọi từ máy chủ của đại lý</h2><p>Đặt khóa scoped trong <code>Authorization: Bearer</code>. Tenant được suy ra từ khóa; không truyền tenant_id để chọn không gian khác. Các yêu cầu có Origin hoặc Sec-Fetch từ trình duyệt bị từ chối.</p><pre>{'Authorization: Bearer $HOMEMATCH_API_KEY\nContent-Type: application/json'}</pre><h2>Chọn scope tối thiểu</h2><ul>{['inventory:read / inventory:write','search:read','analysis:write / analysis:read','jobs:read','usage:read'].map(scope=><li key={scope}><code>{scope}</code></li>)}</ul><p>inventory:write cũng đọc inventory. Các scope khác được cấp riêng. Owner tạo khóa với hạn mức và ngày hết hạn tại <SessionLink plainWhenSignedOut href="/workspace/keys">Khóa API</SessionLink>. Khóa bí mật chỉ hiện một lần; nhóm khóa giữ cùng hạn mức khi luân chuyển.</p></>}
      {slug==='inventory' && <><h2>Đồng bộ theo ID nguồn</h2><p>Upsert theo external_id riêng của đại lý. Replay nội dung y hệt không tạo thao tác mới; thay nội dung cần expected_version hiện hành. Chỉ gửi dữ kiện có nguồn và quyền sử dụng. API public không nhận upload ảnh.</p><h3>Import có kiểm tra</h3><p>Tối đa 25 dòng mỗi import. Stage để dry-run, kiểm tra lỗi và phiên bản trước khi commit qua worker. Giữ identifier để đọc trạng thái; import thành công không tự chứng minh readiness.</p></>}
      {slug==='search' && <><h2>Tìm kiếm không ngầm gọi AI</h2><p>Gửi tiêu chí cấu trúc và đọc shortlist cùng bằng chứng. Dữ kiện chưa rõ bị loại nếu là điều kiện bắt buộc. Ưu tiên mềm không tự trở thành ràng buộc cứng. Tìm kiếm không trừ action.</p><p>Giữ inventory_version của kết quả. Nếu tiếp tục phân tích, kiểm tra phiên bản đầu vào, kho và chính sách trước khi xác nhận.</p></>}
      {slug==='analysis' && <><h2>Xác nhận trước khi phân tích</h2><ol><li>Đọc usage, phiên bản đầu vào, kho và chính sách hiện hành.</li><li>POST analyses với <code>Idempotency-Key</code> và payload đã xác nhận.</li><li>Lưu identifier bền vững qua restart; poll analyses hoặc jobs để đọc kết quả.</li><li>Kiểm tra sổ cái và duyệt bản nháp trước khi gửi khách.</li></ol><p>SUCCEEDED chưa đồng nghĩa trừ action: kiểm tra COMMITTED, RELEASED hoặc UNKNOWN. UNKNOWN giữ capacity và cần đối soát; không tự gọi lại nhà cung cấp. Retry cùng công việc giữ payload và key ban đầu.</p></>}
      {slug==='usage' && <><h2>Đọc số dư có thể sử dụng</h2><p>Phân biệt đã dùng, đang giữ và khả dụng. Một phân tích thành công, hợp lệ mới ghi nhận một action. Replay không trừ thêm; RESERVED và UNKNOWN giữ capacity.</p><p>Số dư kỳ có ngày hết hạn; top-up giữ ngày hết hạn riêng. Sandbox dùng ngân sách nền tảng hữu hạn. Đối chiếu tại <SessionLink plainWhenSignedOut href="/workspace">workspace</SessionLink> hoặc <Link href="/docs/su-dung">hướng dẫn sử dụng</Link>.</p></>}
      {slug==='errors' && <><h2>Xử lý lỗi theo nguyên nhân</h2><dl><dt>401 · Khóa không hợp lệ</dt><dd>Kiểm tra hạn dùng và thu hồi. Không gửi lại bằng khóa đã hết hạn.</dd><dt>403 · Quyền hoặc cửa sổ truy cập</dt><dd>Kiểm tra scope, authority và nơi gọi. Không gọi API public từ trình duyệt.</dd><dt>409 · Xung đột</dt><dd>Đọc lại phiên bản, capacity và yêu cầu đã ghi nhận. Không đổi request key để né xung đột.</dd><dt>422 · Payload không hợp lệ</dt><dd>Kiểm tra DTO đóng, trường bắt buộc và Idempotency-Key.</dd><dt>429 · Giới hạn yêu cầu</dt><dd>Tôn trọng Retry-After, giảm nhịp và backoff. Không retry dồn.</dd></dl><h2>Giới hạn pilot</h2><p>Tối đa 120 request/phút/khóa và 600/phút/tenant, cùng giới hạn IP và queue 100 job chưa terminal. Payload HTTP tối đa 64 KB; văn bản phân tích tối đa 12.000 ký tự và còn chịu policy/entitlement hiện hành.</p><p>V1 là phiên bản API ổn định được hỗ trợ. Các thay đổi cấu trúc yêu cầu phiên bản mới và thông báo trước.</p></>}
    </section>
    <section id="reference"><h2>Tham chiếu hợp đồng public v1</h2><p>Endpoint và trường dưới đây lấy từ hợp đồng public được quản lý trong phiên bản mã nguồn. <a href="/contracts/homematch-v1.openapi.json" download>Tải OpenAPI</a> để xem toàn bộ schema, security và response.</p>
      {endpoints.map(([path,methods])=>Object.entries(methods).map(([method,operation])=><article className="hm-api-endpoint" key={`${method}${path}`}><h3><span className="hm-api-method">{method.toUpperCase()}</span><code>{path}</code></h3><p>{operation.summary}</p>{operation.description && <p>{operation.description}</p>}{operation.parameters?.length>0 && <><h3>Tham số</h3><div className="hm-api-table-wrap"><table className="hm-api-table"><thead><tr><th>Tên</th><th>Vị trí</th><th>Kiểu</th><th>Bắt buộc</th></tr></thead><tbody>{operation.parameters.map(parameter=><tr key={parameter.name}><td><code>{parameter.name}</code></td><td>{parameter.in}</td><td>{schemaName(parameter.schema)}</td><td>{parameter.required?'Có':'Không'}</td></tr>)}</tbody></table></div></>}{operation.requestBody?.content?.['application/json'] && <><h3>Request body</h3><SchemaTable schema={operation.requestBody.content['application/json'].schema}/></>}<h3>Response</h3><ul>{Object.entries(operation.responses||{}).map(([code,value])=><li key={code}><code>{code}</code> · {value.description} {value.content?.['application/json']?.schema && <code>{schemaName(value.content['application/json'].schema)}</code>}</li>)}</ul></article>))}
      {!endpoints.length && <p>Tra cứu endpoint ở các chủ đề Tin đăng, Tìm kiếm, Phân tích và Sử dụng.</p>}
    </section><h2>Ví dụ chạy được</h2><p><a href="/examples/pilot_client.py" download>Client Python sandbox</a> · <a href="/examples/pilot-curl.md" download>Ví dụ curl</a>. Các ví dụ chỉ gọi AI khi có xác nhận chủ ý; dùng host sandbox đã được phê duyệt.</p>
  </DocumentationShell>;
}

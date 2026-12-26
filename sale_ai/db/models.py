"""Read the shared catalog; Sale AI owns only derived embedding writes."""
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    and_,
    case,
    exists,
    or_,
    select,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.database import Base

DIRECTIONS = {"E": "Đông", "W": "Tây", "S": "Nam", "N": "Bắc", "SE": "Đông Nam", "NE": "Đông Bắc", "SW": "Tây Nam", "NW": "Tây Bắc"}
AMENITIES = {"pool": "hồ bơi", "park": "công viên", "school": "gần trường học", "gym": "gym", "supermarket": "siêu thị", "parking": "chỗ đậu xe", "playground": "khu vui chơi trẻ em"}

class Project(Base):
    __tablename__ = "projects"
    __table_args__ = {"info": {"tenant_owned": True, "authority": "transaction-local RLS"}}
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    published: Mapped[bool] = mapped_column(Boolean)
    archived: Mapped[bool] = mapped_column(Boolean)

class Property(Base):
    __tablename__ = "properties"
    __table_args__ = {"info": {"tenant_owned": True, "authority": "transaction-local RLS"}}
    id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"))
    development: Mapped[Project | None] = relationship(lazy="joined")
    property_type: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    city: Mapped[str] = mapped_column(String)
    district: Mapped[str] = mapped_column(String)
    bedrooms: Mapped[int | None] = mapped_column(Integer)
    area: Mapped[float] = mapped_column(Float)
    price: Mapped[int] = mapped_column(BigInteger)
    floor: Mapped[int | None] = mapped_column(Integer)
    storeys: Mapped[int | None] = mapped_column(Integer)
    balcony: Mapped[str | None] = mapped_column(String)
    entrance_direction: Mapped[str | None] = mapped_column(String)
    amenity_codes: Mapped[list | None] = mapped_column("amenities", JSON)
    description: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    availability: Mapped[str] = mapped_column(String)
    published: Mapped[bool] = mapped_column(Boolean)
    archived: Mapped[bool] = mapped_column(Boolean)
    verified_info: Mapped[list] = mapped_column(JSON)
    unverified_info: Mapped[list] = mapped_column(JSON)

    @classmethod
    def searchable(cls):
        project_visible = exists(select(Project.id).where(Project.id == cls.project_id, Project.published.is_(True), Project.archived.is_(False)))
        return and_(cls.availability == "AVAILABLE", cls.published.is_(True), cls.archived.is_(False), or_(cls.project_id.is_(None), project_visible))

    # Presentation adapters for existing ticket payloads, not stored catalog copies.
    @property
    def project(self):
        return self.development.name if self.development else self.title
    @property
    def area_m2(self):
        return self.area
    @property
    def amenities(self):
        codes=self.amenity_codes or []
        if isinstance(codes,dict):
            codes=[code for code,value in codes.items() if value is True]
        return [AMENITIES.get(code, code) for code in codes]
    @hybrid_property
    def direction(self):
        code = self.balcony if self.property_type == "APARTMENT" else self.entrance_direction
        return DIRECTIONS.get(code)
    @direction.expression
    def direction(cls):  # noqa: N805 -- SQLAlchemy hybrid expression receives the class
        code = case((cls.property_type == "APARTMENT", cls.balcony), else_=cls.entrance_direction)
        return case(DIRECTIONS, value=code, else_=None)
    def to_dict(self):
        return {
            "id": self.id, "property_type": self.property_type, "title": self.title,
            "city": self.city, "project": self.project, "project_id": self.project_id,
            "district": self.district, "bedrooms": self.bedrooms,
            "area_m2": self.area, "area": self.area, "price": self.price,
            "floor": self.floor, "storeys": self.storeys, "direction": self.direction,
            "amenities": self.amenities, "description": self.description or "",
            "status": {"AVAILABLE": "available", "HELD": "reserved", "SOLD": "sold"}.get(self.availability, "unknown"),
            "verified_info": self.verified_info or [], "unverified_info": self.unverified_info or [],
        }

class PropertyEmbedding(Base):
    __tablename__ = "property_embeddings"
    __table_args__ = {"info": {"tenant_owned": True, "authority": "transaction-local RLS"}}
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), primary_key=True)
    model: Mapped[str] = mapped_column(String, primary_key=True)
    text_hash: Mapped[str] = mapped_column(String)
    vector: Mapped[list] = mapped_column(JSON)
